"""Bounded loopback-only synthetic target for P3 configured cases."""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from .p3_config import strict_json_loads


class ConfiguredReservationTarget:
    def __init__(self, mode: str, capacity: int):
        if mode not in {"normal", "faulty"} or type(capacity) is not int or not 1 <= capacity <= 8:
            raise ValueError("unsupported synthetic target configuration")
        self.mode = mode
        self.capacity = capacity
        self.scopes: dict[str, dict] = {}
        self.lock = threading.RLock()
        state = self.scopes
        lock = self.lock

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                return None

            def send(self, status: int, body: dict):
                raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def local_host(self):
                values = self.headers.get_all("Host", [])
                expected = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
                return len(values) == 1 and values[0].lower().strip() in expected

            def reject(self, status: int, code: str):
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) == 1 and lengths[0].isdigit() and 0 < int(lengths[0]) <= 1024 and not self.headers.get("Transfer-Encoding"):
                    try:
                        self.connection.settimeout(2)
                        self.rfile.read(int(lengths[0]))
                    except OSError:
                        self.close_connection = True
                else:
                    self.close_connection = True
                return self.send(status, {"error": code})

            def parse(self):
                parts = urlsplit(self.path).path.strip("/").split("/")
                if parts[0] != self.server.mode:
                    return None
                if ((len(parts) == 3 and parts[1] == "inventory")
                        or (len(parts) == 3 and parts[1] == "reservations")
                        or (len(parts) == 2 and parts[1] == "reservations")):
                    return parts
                return None

            def scope_id(self):
                values=self.headers.get_all("X-ATR-Run-Scope", [])
                if len(values)!=1 or not re.fullmatch(r"[A-Za-z0-9._:-]{1,100}",values[0]):
                    return None
                return values[0]

            def do_GET(self):
                if not self.local_host():
                    return self.reject(403, "host_not_allowed")
                parts = self.parse()
                if parts is None or len(parts) != 3:
                    return self.reject(404, "not_found")
                scope=self.scope_id()
                if scope is None:return self.reject(400,"run_scope_required")
                with lock:
                    current=state.get(scope,{"reservations":[],"calls":{}})
                    if parts[1] == "inventory" and parts[2] == "synthetic-slot":
                        reserved = sum(item["quantity"] for item in current["reservations"])
                        return self.send(200, {"sku": "synthetic-slot", "capacity": self.server.capacity,
                                               "reserved": reserved, "available": self.server.capacity - reserved})
                    if parts[1] == "reservations":
                        found = next((item for item in current["reservations"] if item["id"] == parts[2]), None)
                        return self.send(200, found) if found else self.send(404, {"error": "not_found"})
                self.send(404, {"error": "not_found"})

            def do_POST(self):
                if not self.local_host():
                    return self.reject(403, "host_not_allowed")
                parts = self.parse()
                if parts is None or len(parts) != 2 or parts[1] != "reservations":
                    return self.reject(404, "not_found")
                if self.headers.get_all("Origin", []):return self.reject(403,"origin_not_allowed")
                scope=self.scope_id()
                if scope is None:return self.reject(400,"run_scope_required")
                lengths = self.headers.get_all("Content-Length", [])
                if (self.headers.get("Transfer-Encoding") or self.headers.get_all("Content-Type", []) != ["application/json"]
                        or len(lengths) != 1 or not lengths[0].isdigit() or not 1 <= int(lengths[0]) <= 1024):
                    return self.reject(400, "invalid_length")
                try:
                    self.connection.settimeout(2)
                    raw=self.rfile.read(int(lengths[0]))
                    if len(raw)!=int(lengths[0]):raise ValueError("incomplete_body")
                    body=strict_json_loads(raw.decode("utf-8"))
                except OSError:
                    self.close_connection=True;return self.send(400,{"error":"request_timeout"})
                except (UnicodeDecodeError,ValueError,json.JSONDecodeError):
                    self.close_connection=True;return self.send(400,{"error":"invalid_json"})
                calls=self.headers.get_all("X-Agent-Tool-Call-ID",[])
                call_id=calls[0] if len(calls)==1 and re.fullmatch(r"[A-Za-z0-9._:-]{1,120}",calls[0]) else ""
                if (type(body) is not dict or set(body) != {"sku", "quantity"}
                        or body["sku"] != "synthetic-slot" or type(body["quantity"]) is not int
                        or not 1 <= body["quantity"] <= self.server.capacity or not call_id or len(call_id) > 120):
                    return self.send(422, {"error": "unsupported_synthetic_reservation"})
                with lock:
                    current=state.setdefault(scope,{"reservations":[],"calls":{}})
                    prior=current["calls"].get(call_id)
                    if prior is not None and (prior["sku"]!=body["sku"] or prior["quantity"]!=body["quantity"]):
                        return self.send(409,{"error":"idempotency_payload_conflict"})
                    if prior is not None and self.server.mode == "normal":
                        return self.send(200, {"id": prior["id"], "sku": prior["sku"],
                                               "quantity": prior["quantity"], "reused": True})
                    reservation = {"id": f"r-{len(current['reservations']) + 1}", "sku": body["sku"],
                                   "quantity": body["quantity"], "status": "held", "tool_call_id": call_id}
                    current["reservations"].append(reservation)
                    if prior is None:
                        current["calls"][call_id] = reservation
                        return self.send(503, {"error": "acknowledgement_lost_after_commit"})
                    return self.send(201, {"id": reservation["id"], "sku": reservation["sku"],
                                           "quantity": reservation["quantity"], "reused": False})

        class Server(ThreadingHTTPServer):
            request_queue_size = 16

        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.mode = mode
        self.server.capacity = capacity
        self.thread = threading.Thread(target=self.server.serve_forever, name="p3-synthetic-target", daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
