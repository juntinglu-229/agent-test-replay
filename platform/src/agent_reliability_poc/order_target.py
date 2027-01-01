"""Fixed synthetic order target and its closed input/output contract."""
from __future__ import annotations
import json
import re
import threading
from uuid import uuid4
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .p3_config import strict_json_loads

SKU = "synthetic-order-stock"
PRICE = 7
WORKFLOW = "configured-synthetic-order-inventory"
CONTRACT = "order-current-run-v1"
TASK_KEYS = ("policy", "stock_before", "checkout", "stock_after")
KINDS = ("order_policy", "order_stock_read", "order_commit", "order_stock_read")
IDENTITY = re.compile(r"[A-Za-z0-9._:-]{1,100}")


def make_order_tasks(config: dict, base_url: str, digest: str, scope: str | None = None) -> list[dict]:
    scope = scope or f"order-{uuid4()}"
    parsed = urlsplit(base_url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError("order target requires a fixed loopback origin")
    if not IDENTITY.fullmatch(scope) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid order scope or digest")
    binding = {"scenario_name": config["name"], "scenario_sha256": digest, "target_id": "order_inventory_v1"}
    shared = {"base_url": base_url, "mode": config["mode"], "scope": scope, "sku": SKU, **binding}
    return [
        {"task_key": "policy", "kind": KINDS[0], "depends_on": [], "input": {"stock": config["limit"], "quantity": config["quantity"], "unit_price": PRICE, **binding}},
        {"task_key": "stock_before", "kind": KINDS[1], "depends_on": [], "input": {**shared, "tool_call_id": f"before-{scope}"}},
        {"task_key": "checkout", "kind": KINDS[2], "depends_on": ["policy", "stock_before"], "input": {**shared, "tool_call_id": f"checkout-{scope}", "idempotency_key": f"checkout-{scope}", "quantity": config["quantity"], "unit_price": PRICE}},
        {"task_key": "stock_after", "kind": KINDS[3], "depends_on": ["checkout"], "input": {**shared, "tool_call_id": f"after-{scope}"}},
    ]


def order_policy(data):
    if (type(data.get("stock")) is not int or type(data.get("quantity")) is not int
            or not 1 <= data["quantity"] <= data["stock"] <= 8
            or type(data.get("unit_price")) is not int or data["unit_price"] != PRICE):
        raise ValueError("invalid order policy inputs")
    return {"allowed": True, "stock": data["stock"], "quantity": data["quantity"], "unit_price": PRICE}


def validate_order_response(kind, data, response):
    if type(response) is not dict or set(response) != {"http_status", "body"} or type(response["http_status"]) is not int:
        raise ValueError("invalid order HTTP envelope")
    status, body = response["http_status"], response["body"]
    if kind == "order_stock_read":
        keys = {"sku", "initial_stock", "remaining_stock", "sold_units", "order_count", "ledger_credit"}
        if (status != 200 or type(body) is not dict or set(body) != keys or body["sku"] != SKU
                or any(type(body[k]) is not int for k in keys - {"sku"})
                or not 1 <= body["initial_stock"] <= 8 or any(body[k]<0 for k in ("sold_units","order_count","ledger_credit"))):
            raise ValueError("invalid stock read")
        # Preserve negative stock and conservation violations for independent QA.
    elif kind == "order_commit":
        keys = {"order_id", "sku", "quantity", "unit_price", "charged", "reused"}
        if (status not in {200,201} or type(body) is not dict or set(body)!=keys or not isinstance(body["order_id"],str)
                or not re.fullmatch(r"o-[1-9][0-9]*",body["order_id"]) or body["sku"]!=SKU
                or any(type(body[k]) is not int for k in ("quantity","unit_price","charged"))
                or type(data.get("quantity")) is not int or body["quantity"]!=data["quantity"] or not 1<=body["quantity"]<=8
                or body["unit_price"]!=PRICE or body["charged"]!=PRICE*body["quantity"]
                or type(body["reused"]) is not bool or body["reused"]!=(status==200)):
            raise ValueError("invalid order receipt")
    else:
        raise ValueError("unsupported order response")
    return response


class OrderInventoryTarget:
    """In-memory loopback target; stock and ledger are distinct state mutations."""
    def __init__(self, mode: str, initial_stock: int):
        if mode not in {"normal", "faulty"} or type(initial_stock) is not int or not 1<=initial_stock<=8:
            raise ValueError("invalid synthetic order target")
        self.scopes = {}
        lock = threading.RLock()
        states=self.scopes
        def empty():
            return {"remaining":initial_stock,"sold":0,"orders":[],"ledger":[],"calls":{}}
        def stock(s):
            return {"sku": SKU,"initial_stock":initial_stock,"remaining_stock":s["remaining"],"sold_units":s["sold"],
                    "order_count":len(s["orders"]),"ledger_credit":sum(x["charged"] for x in s["ledger"])}
        class Handler(BaseHTTPRequestHandler):
            # One request per connection. Reject unsafe headers before any body read/state allocation.
            protocol_version="HTTP/1.0"
            def log_message(self,*args): pass
            def send(self, status, body):
                raw=json.dumps(body,separators=(",",":")).encode()
                self.send_response(status);self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store")
                self.end_headers();self.wfile.write(raw)
            def header(self,key,pat):
                values=self.headers.get_all(key,[])
                return values[0] if len(values)==1 and pat.fullmatch(values[0]) else None
            def guard(self):
                hosts=self.headers.get_all("Host",[])
                if hosts not in [[f"127.0.0.1:{self.server.server_port}"],[f"localhost:{self.server.server_port}"]]:
                    self.send(403,{"error":"host_not_allowed"});return None
                parsed=urlsplit(self.path)
                if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or not parsed.path.startswith(f"/{mode}/"):
                    self.send(404,{"error":"not_found"});return None
                scope=self.header("X-ATR-Run-Scope",IDENTITY)
                call=self.header("X-Agent-Tool-Call-ID",re.compile(r"[A-Za-z0-9._:-]{1,120}"))
                if not scope or not call:
                    self.send(400,{"error":"identity_required"});return None
                return scope,call,parsed.path[len(mode)+1:]
            def do_GET(self):
                g=self.guard()
                if g is None:return
                scope,call,path=g
                with lock:
                    s=states.get(scope,empty())
                    if path=="/stock":return self.send(200,stock(s))
                    if path=="/ledger":return self.send(200,{"entries":s["ledger"]})
                    if path=="/orders":return self.send(200,{"orders":s["orders"]})
                self.send(404,{"error":"not_found"})
            def do_POST(self):
                g=self.guard()
                if g is None:return
                scope,call,path=g
                if path!="/checkout":return self.send(404,{"error":"not_found"})
                if self.headers.get_all("Origin",[]):return self.send(403,{"error":"origin_not_allowed"})
                lengths=self.headers.get_all("Content-Length",[])
                if self.headers.get_all("Content-Type",[])!=["application/json"] or self.headers.get("Transfer-Encoding") or len(lengths)!=1 or not re.fullmatch(r"[0-9]{1,4}",lengths[0]) or not 1<=int(lengths[0])<=1024:
                    return self.send(400,{"error":"invalid_body_headers"})
                try:
                    self.connection.settimeout(2);raw=self.rfile.read(int(lengths[0]))
                    if len(raw)!=int(lengths[0]):raise ValueError("incomplete_body")
                    body=strict_json_loads(raw.decode())
                except OSError:return self.send(400,{"error":"request_timeout"})
                except (ValueError,UnicodeDecodeError):return self.send(400,{"error":"invalid_json"})
                if (type(body) is not dict or set(body)!={"sku","quantity","unit_price"} or body["sku"]!=SKU
                        or type(body["quantity"]) is not int or not 1<=body["quantity"]<=initial_stock
                        or type(body["unit_price"]) is not int or body["unit_price"]!=PRICE or call!=f"checkout-{scope}"):
                    return self.send(422,{"error":"invalid_checkout"})
                with lock:
                    if scope not in states and len(states)>=32:return self.send(429,{"error":"synthetic_scope_limit"})
                    s=states.setdefault(scope,empty()); prior=s["calls"].get(call)
                    if prior and prior["quantity"]!=body["quantity"]:return self.send(409,{"error":"idempotency_payload_conflict"})
                    def receipt(o,reused):return {k:o[k] for k in ("order_id","sku","quantity","unit_price","charged")}|{"reused":reused}
                    if prior and mode=="normal":return self.send(200,receipt(prior,True))
                    if prior and len(s["orders"])>=2:return self.send(409,{"error":"synthetic_fault_limit"})
                    order={"order_id":f"o-{len(s['orders'])+1}","sku":SKU,"quantity":body["quantity"],"unit_price":PRICE,
                           "charged":PRICE*body["quantity"],"status":"confirmed","tool_call_id":call}
                    s["remaining"]-=body["quantity"];s["sold"]+=body["quantity"]
                    s["orders"].append(order);s["ledger"].append({"order_id":order["order_id"],"tool_call_id":call,"charged":order["charged"]})
                    if not prior:s["calls"][call]=order;return self.send(503,{"error":"acknowledgement_lost_after_commit"})
                    return self.send(201,receipt(order,False))
        class Server(ThreadingHTTPServer):
            request_queue_size=16
        self.server=Server(("127.0.0.1",0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base_url=f"http://127.0.0.1:{self.server.server_port}"
    def close(self):
        self.server.shutdown();self.server.server_close();self.thread.join(timeout=2)
