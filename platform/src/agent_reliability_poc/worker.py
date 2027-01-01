"""Single-task, lease-renewing worker process."""
from __future__ import annotations

import argparse
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .store import Store
from .order_target import SKU as ORDER_SKU, PRICE as ORDER_PRICE, order_policy, validate_order_response, IDENTITY as ORDER_IDENTITY


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class UnexpectedHTTPStatus(RuntimeError):
    pass


def _local_request(base_url: str, mode: str, path: str, method: str,
                   scope: str, tool_call_id: str, body: dict | None = None) -> dict:
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.port is None:
        raise ValueError("worker target must be explicit loopback HTTP")
    if not path.startswith("/") or ".." in path.split("/") or mode not in {"normal", "faulty"}:
        raise ValueError("invalid synthetic target path")
    url = f"{base_url.rstrip('/')}/{mode}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"X-ATR-Run-Scope": scope, "X-Agent-Tool-Call-ID": tool_call_id,
               "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        response = opener.open(request, timeout=2)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("synthetic target response exceeds size limit")
        parsed_body = json.loads(raw.decode("utf-8"))
        if type(parsed_body) is not dict:
            raise ValueError("synthetic target response must be a JSON object")
        return {"http_status": response.code, "body": parsed_body}


class InvalidBusinessResponse(RuntimeError):
    pass


def _validate_response(kind: str, data: dict, response: dict) -> dict:
    if type(response) is not dict or set(response) != {"http_status", "body"} or type(response["http_status"]) is not int:
        raise InvalidBusinessResponse("invalid HTTP response envelope")
    status, body = response["http_status"], response["body"]
    if kind == "inventory_read":
        if status != 200:
            raise UnexpectedHTTPStatus(f"inventory returned HTTP {status}")
        if (type(body) is not dict or set(body) != {"sku", "capacity", "reserved", "available"}
                or body["sku"] != data["sku"]
                or any(type(body[k]) is not int for k in ("capacity", "reserved", "available"))
                or body["capacity"] < 0 or body["reserved"] < 0
                or body["available"] != body["capacity"] - body["reserved"]):
            raise InvalidBusinessResponse("invalid inventory business response")
        # Capacity violations are independently detected by QA; retain valid evidence.
    elif kind == "reservation_create":
        if not 200 <= status < 300:
            raise UnexpectedHTTPStatus(f"reservation returned HTTP {status}")
        if (status not in {200, 201} or type(body) is not dict
                or set(body) != {"id", "sku", "quantity", "reused"}
                or not isinstance(body["id"], str) or not body["id"]
                or body["sku"] != data["sku"] or type(body["quantity"]) is not int
                or type(data["quantity"]) is not int or body["quantity"] != data["quantity"]
                or body["quantity"] <= 0 or type(body["reused"]) is not bool
                or (status == 200) != body["reused"]):
            raise InvalidBusinessResponse("invalid reservation business response")
    else:
        raise ValueError("unsupported response kind")
    return response


def _perform(task: dict, store: Store, worker_id: str, fence: int,
             pause_after_response_marker: str | None, heartbeat_lost: threading.Event) -> dict:
    if heartbeat_lost.is_set():
        raise RuntimeError("worker lease lost before handler start")
    data = task["input"]
    kind = task["kind"]
    if kind == "policy_check":
        if (type(data.get("quantity")) is not int or type(data.get("capacity")) is not int
                or not isinstance(data.get("rule_version"), str) or not data["rule_version"]):
            raise InvalidBusinessResponse("invalid policy inputs")
        allowed = 0 < data["quantity"] <= data["capacity"]
        if not allowed:
            raise RuntimeError("policy denied the requested reservation")
        return {"allowed": allowed, "capacity": data["capacity"], "quantity": data["quantity"],
                "rule_version": data["rule_version"]}
    if kind == "inventory_read":
        response = _local_request(data["base_url"], data["mode"], f"/inventory/{data['sku']}", "GET",
                                  data["scope"], data["tool_call_id"])
        return _validate_response(kind, data, response)
    if kind == "reservation_create":
        effect = store.prepare_effect(worker_id, task["task_id"], fence, data["idempotency_key"],
                                      {"mode": data["mode"], "sku": data["sku"], "quantity": data["quantity"]})
        if effect["state"] == "COMMITTED":
            # Committed is a durable receipt, not proof of business success.
            # Never resend a cached failed/ambiguous effect: it may have side effects.
            return _validate_response(kind, data, effect["result"])
        response = _local_request(data["base_url"], data["mode"], "/reservations", "POST",
                                  data["scope"], data["tool_call_id"],
                                  {"sku": data["sku"], "quantity": data["quantity"]})
        if pause_after_response_marker:
            marker = Path(pause_after_response_marker)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps({"worker_id": worker_id, "status": response["http_status"],
                                          "effect": "target responded; local effect receipt not committed"}), encoding="utf-8")
            threading.Event().wait()
        if not store.complete_effect(worker_id, task["task_id"], fence, effect["effect_id"], response):
            raise RuntimeError("lease lost while committing effect receipt")
        return _validate_response(kind, data, response)
    if kind == "order_policy":
        return order_policy(data)
    if kind in {"order_stock_read", "order_commit"}:
        import re
        parsed = urllib.parse.urlsplit(data["base_url"])
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None
                or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
                or data.get("sku") != ORDER_SKU or data.get("target_id") != "order_inventory_v1"
                or not ORDER_IDENTITY.fullmatch(data["scope"]) or data.get("mode") not in {"normal","faulty"}
                or not re.fullmatch("[0-9a-f]{64}",data["scenario_sha256"])):
            raise ValueError("invalid registered order input")
        scope=data["scope"];call=data["tool_call_id"]
        if kind == "order_stock_read":
            if call not in {f"before-{scope}",f"after-{scope}"}:
                raise ValueError("invalid order read identity")
            return validate_order_response(kind,data,_local_request(data["base_url"],data["mode"],"/stock","GET",scope,call))
        if (call != f"checkout-{scope}" or data["idempotency_key"] != call
                or type(data.get("quantity")) is not int or not 1<=data["quantity"]<=8
                or type(data.get("unit_price")) is not int or data["unit_price"]!=ORDER_PRICE):
            raise ValueError("invalid order commit identity or payload")
        request_body={"sku":ORDER_SKU,"quantity":data["quantity"],"unit_price":ORDER_PRICE}
        effect=store.prepare_effect(worker_id,task["task_id"],fence,call,{"mode":data["mode"],**request_body})
        if effect["state"]=="COMMITTED":
            return validate_order_response(kind,data,effect["result"])
        response=_local_request(data["base_url"],data["mode"],"/checkout","POST",scope,call,request_body)
        if pause_after_response_marker:
            marker=Path(pause_after_response_marker);marker.parent.mkdir(parents=True,exist_ok=True)
            marker.write_text(json.dumps({"worker_id":worker_id,"status":response["http_status"],"effect":"target responded; local effect receipt not committed"}),encoding="utf8")
            threading.Event().wait()
        # A valid business receipt is required before recording COMMITTED.
        # The intentionally killed first worker records only a PREPARED effect;
        # a surviving worker receiving an ambiguous 503 fails closed.
        validated=validate_order_response(kind,data,response)
        if not store.complete_effect(worker_id,task["task_id"],fence,effect["effect_id"],validated):
            raise RuntimeError("lease lost while committing order effect receipt")
        return validated
    raise ValueError("unsupported task kind")


def run_once(db_path: str | Path, worker_id: str, run_id: str, task_key: str | None = None,
             lease_seconds: float = 1.5, pause_after_response_marker: str | None = None,
             pause_before_handler_marker: str | None = None) -> dict:
    store = Store(db_path)
    claim = store.claim_task(worker_id, run_id=run_id, task_key=task_key, lease_seconds=lease_seconds)
    if claim is None:
        return {"claimed": False, "worker_id": worker_id}
    stopped, lost = threading.Event(), threading.Event()
    interval = max(0.03, min(0.25, lease_seconds / 3))
    def renew():
        while not stopped.wait(interval):
            if not store.heartbeat(worker_id, claim["task_id"], claim["fence"], lease_seconds):
                lost.set()
                return
    heartbeat = threading.Thread(target=renew, name=f"heartbeat-{worker_id}", daemon=True)
    heartbeat.start()
    try:
        if pause_before_handler_marker is not None:
            marker = Path(pause_before_handler_marker)
            marker.write_text(json.dumps({"worker_id":worker_id,"task_id":claim["task_id"],"fence":claim["fence"],"point":"post_claim_pre_handler"}),encoding="utf8")
            threading.Event().wait()
        result = _perform(claim, store, worker_id, claim["fence"], pause_after_response_marker, lost)
        if lost.is_set():
            return {"claimed": True, "completed": False, "reason": "lease_lost", "fence": claim["fence"]}
        completed = store.finish_task(worker_id, claim["task_id"], claim["fence"], result)
        return {"claimed": True, "completed": completed, "task_key": claim["task_key"],
                "fence": claim["fence"], "result": result,
                "execution_status": "SUCCEEDED" if completed else "STALE",
                "success": completed}
    except Exception as exc:
        recorded = store.finish_task(worker_id, claim["task_id"], claim["fence"], {},
                                     status="FAILED", error={"type": type(exc).__name__, "message": str(exc)[:200]})
        return {"claimed": True, "completed": recorded, "task_key": claim["task_key"],
                "fence": claim["fence"], "error": {"type": type(exc).__name__},
                "execution_status": "FAILED" if recorded else "STALE",
                "success": False}
    finally:
        stopped.set()
        heartbeat.join(timeout=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--task-key")
    parser.add_argument("--lease-seconds", type=float, default=1.5)
    parser.add_argument("--pause-after-response-marker")
    parser.add_argument("--pause-before-handler-marker")
    args = parser.parse_args()
    result = run_once(args.db, args.worker_id, args.run_id, args.task_key,
                      args.lease_seconds, args.pause_after_response_marker, args.pause_before_handler_marker)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")), flush=True)
    if not result.get("claimed"):
        raise SystemExit(3)
    if result.get("completed") is False:
        raise SystemExit(2)
    if not result.get("success"):
        raise SystemExit(4)


if __name__ == "__main__":
    main()
