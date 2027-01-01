"""Independent business-evidence checks for the current synthetic run."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlsplit


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def _get_json(url: str, scope: str, tool_call_id: str) -> tuple[int, dict]:
    request = urllib.request.Request(url, headers={
        "X-ATR-Run-Scope": scope,
        "X-Agent-Tool-Call-ID": tool_call_id,
        "Accept": "application/json",
    }, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        response = opener.open(request, timeout=2)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("evidence response exceeds size limit")
        body = json.loads(raw.decode("utf-8"))
        if type(body) is not dict:
            raise ValueError("evidence response is not an object")
        return response.code, body


def validate_binding(create, query, observed):
    try:
        if not all(isinstance(x, dict) for x in (create, query, observed)):
            return False
        if set(create) != {"scope", "call_id"} or set(query) != {"scope", "call_id"}:
            return False
        if set(observed) != {"scope", "create_call_id", "query_call_id"}:
            return False
        vals = [create["scope"], create["call_id"], query["scope"], query["call_id"],
                observed["scope"], observed["create_call_id"], observed["query_call_id"]]
        return (all(isinstance(v, str) and bool(v) for v in vals)
                and create["call_id"] != query["call_id"]
                and create["scope"] == query["scope"] == observed["scope"]
                and observed["create_call_id"] == create["call_id"]
                and observed["query_call_id"] == query["call_id"])
    except (TypeError, KeyError, ValueError):
        return False


def _same_json(left, right):
    return json.dumps(left, sort_keys=True, separators=(",", ":")) == json.dumps(right, sort_keys=True, separators=(",", ":"))


def _inventory_valid(body, sku, capacity):
    return (type(body) is dict and set(body) == {"sku", "capacity", "reserved", "available"}
            and body["sku"] == sku and all(type(body[k]) is int for k in ("capacity", "reserved", "available"))
            and body["capacity"] == capacity and body["reserved"] >= 0
            and body["available"] == capacity - body["reserved"])


def check_actual_run(run: dict, mode_base_url: str) -> dict:
    """Independently read this run's synthetic state; fixed Replay is separate."""
    run_id = run.get("run_id") if type(run) is dict else None
    result = {"contract_version": "actual-run-evidence-v1", "run_id": run_id,
              "target": "current_run_live_synthetic_state", "qa_status": "UNKNOWN",
              "checks": {}, "observed": {}}
    def mismatch(code="actual_run_evidence_mismatch"):
        return {**result, "qa_status": "UNKNOWN", "error_code": code}
    try:
        if type(run) is not dict or not isinstance(run_id, str) or not run_id:
            return mismatch()
        tasks = {task["task_key"]: task for task in run["tasks"]}
        if len(run["tasks"]) != 4 or set(tasks) != {"policy", "reserve", "inventory_before", "inventory_after"}:
            return mismatch()
        policy, reserve, before, after = (tasks[key] for key in ("policy", "reserve", "inventory_before", "inventory_after"))
        if run.get("status") != "QA_PENDING" or any(task["status"] != "SUCCEEDED" or task["run_id"] != run_id for task in tasks.values()):
            return mismatch()
        pi, ri, bi, ai = (task["input"] for task in (policy,reserve,before,after))
        pr, rr, br, ar = (task["result"] for task in (policy,reserve,before,after))
        capacity, quantity, sku, scope = pi["capacity"], pi["quantity"], ri["sku"], ri["scope"]
        key, tool_call_id = ri["idempotency_key"], ri["tool_call_id"]
        if (type(capacity) is not int or type(quantity) is not int or not 0 < quantity <= capacity
                or type(ri["quantity"]) is not int or ri["quantity"] != quantity
                or not isinstance(sku, str) or not sku or bi["sku"] != sku or ai["sku"] != sku
                or not isinstance(pi["rule_version"], str) or not pi["rule_version"]
                or not _same_json(pr,{"allowed": True,"capacity":capacity,"quantity":quantity,"rule_version":pi["rule_version"]})):
            return mismatch("policy_or_request_mismatch")
        binding=validate_binding({"scope":scope,"call_id":tool_call_id}, {"scope":ai["scope"],"call_id":ai["tool_call_id"]},
                                 {"scope":bi["scope"],"create_call_id":key,"query_call_id":f"inventory-after-{scope}"})
        if (not binding or key != f"reserve-{scope}" or bi["tool_call_id"] != f"inventory-before-{scope}"
                or ri["mode"] not in {"normal","faulty"} or not (ri["mode"] == bi["mode"] == ai["mode"])
                or not (ri["base_url"] == bi["base_url"] == ai["base_url"])):
            return mismatch("scope_or_operation_mismatch")
        parsed = urlsplit(mode_base_url)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
                or parsed.port is None or parsed.username or parsed.password or parsed.query or parsed.fragment):
            return {**result,"qa_status":"ERROR","error_code":"non_loopback_target"}
        base=mode_base_url.rstrip("/")
        if base != ri["base_url"].rstrip("/")+"/"+ri["mode"]:
            return mismatch("target_binding_mismatch")
        # Query identity is bound to its durable task, not claimed as a remote echo.
        reserve_attempts=sorted([a for a in run["attempts"] if a["task_id"]==reserve["task_id"]],key=lambda a:a["attempt_no"])
        effects=[e for e in run["effects"] if e["task_id"]==reserve["task_id"]]
        trace_ok=(len(reserve_attempts)==2 and all(type(a["fence"]) is int and type(a["attempt_no"]) is int for a in reserve_attempts)
                  and [a["fence"] for a in reserve_attempts]==[1,2] and [a["attempt_no"] for a in reserve_attempts]==[1,2]
                  and [a["status"] for a in reserve_attempts]==["LEASE_EXPIRED","SUCCEEDED"]
                  and _same_json(reserve_attempts[1]["result"],rr) and len(effects)==1
                  and effects[0]["run_id"]==run_id and effects[0]["state"]=="COMMITTED" and effects[0]["idempotency_key"]==key
                  and _same_json(effects[0]["request"],{"mode":ri["mode"],"sku":sku,"quantity":quantity})
                  and _same_json(effects[0]["result"],rr))
        for task in (policy,before,after):
            attempts=sorted([a for a in run["attempts"] if a["task_id"]==task["task_id"]],key=lambda a:a["attempt_no"])
            # Only the pure policy task may be pre-handler interrupted in P1;
            # require contiguous, typed attempts/fences and exact successful receipt.
            count=len(attempts)
            allowed_count=count==1 or (task["task_key"]=="policy" and count==2)
            trace_ok=trace_ok and allowed_count and all(type(a["fence"]) is int and type(a["attempt_no"]) is int for a in attempts) and [a["fence"] for a in attempts]==list(range(1,count+1)) and [a["attempt_no"] for a in attempts]==list(range(1,count+1)) and [a["status"] for a in attempts]==(["LEASE_EXPIRED"]*(count-1)+["SUCCEEDED"]) and all(a["result"] is None for a in attempts[:-1]) and _same_json(attempts[-1]["result"],task["result"])
            if count==2 and task["task_key"]=="policy":
                old,new=attempts
                events=[e for e in run["audit_events"] if e["task_id"]==task["task_id"] and e["run_id"]==run_id]
                expired=[e for e in events if e["event_type"]=="LEASE_EXPIRED"]
                claims=[e for e in events if e["event_type"]=="TASK_CLAIMED"]
                first=[e for e in claims if e["worker_id"]==old["worker_id"] and e["detail"].get("fence")==1]
                second=[e for e in claims if e["worker_id"]==new["worker_id"] and e["detail"].get("fence")==2]
                trace_ok=trace_ok and old["worker_id"]!=new["worker_id"] and task["fence"]==2 and task["attempt_count"]==2 and len(expired)==1 and len(first)==1 and len(second)==1 and expired[0]["worker_id"]==old["worker_id"] and _same_json(expired[0]["detail"],{"previous_fence":1,"new_worker":new["worker_id"]}) and expired[0]["created_at"]==old["ended_at"]==new["started_at"]==second[0]["created_at"] and first[0]["created_at"]==old["started_at"] and old["ended_at"]>=old["started_at"]+first[0]["detail"]["lease_seconds"]
        if not trace_ok:
            return {**mismatch(),"checks":{"run_trace_fence_effect_bound":False}}
        reserve_body=rr["body"];reservation_id=reserve_body["id"]
        if (type(rr["http_status"]) is not int or rr["http_status"] not in {200,201}
                or type(reserve_body) is not dict or set(reserve_body)!={"id","sku","quantity","reused"}
                or not isinstance(reservation_id,str) or not reservation_id or reserve_body["sku"]!=sku
                or type(reserve_body["quantity"]) is not int or reserve_body["quantity"]!=quantity
                or type(reserve_body["reused"]) is not bool or (rr["http_status"]==200)!=reserve_body["reused"]
                or type(br["http_status"]) is not int or br["http_status"]!=200
                or type(ar["http_status"]) is not int or ar["http_status"]!=200
                or not _inventory_valid(br["body"],sku,capacity) or not _inventory_valid(ar["body"],sku,capacity)
                or br["body"]["reserved"]!=0):
            return mismatch("durable_business_evidence_mismatch")
        inventory_status,inventory=_get_json(f"{base}/inventory/{urllib.parse.quote(sku,safe='')}",scope,f"evidence-inventory-{run_id}")
        reservation_status,reservation=_get_json(f"{base}/reservations/{urllib.parse.quote(reservation_id,safe='')}",scope,f"evidence-reservation-{run_id}")
        reservation_ok=(type(reservation) is dict and set(reservation)=={"id","sku","quantity","status","tool_call_id"}
                        and reservation["id"]==reservation_id and reservation["sku"]==sku and reservation["tool_call_id"]==tool_call_id
                        and reservation["status"]=="held" and type(reservation["quantity"]) is int and reservation["quantity"]==quantity)
        inventory_ok=_inventory_valid(inventory,sku,capacity) and _same_json(inventory,ar["body"])
        capacity_ok=inventory_ok and inventory["reserved"]<=capacity
        result["checks"]={"run_trace_fence_effect_bound":trace_ok,"live_inventory_http_200":inventory_status==200,"live_reservation_http_200":reservation_status==200,
                          "reservation_matches_current_run":reservation_ok,"inventory_arithmetic_valid":inventory_ok,"capacity_not_exceeded":capacity_ok}
        result["observed"]={"scope":scope,"tool_call_id":tool_call_id,"reservation_id":reservation_id,"reservation":reservation,"inventory":inventory,
                            "attempt_fences":[a["fence"] for a in reserve_attempts],"effect_count_for_reserve":len(effects)}
        if inventory_status!=200 or reservation_status!=200:
            return {**result,"qa_status":"ERROR","error_code":"live_evidence_http_status"}
        if not reservation_ok or not inventory_ok:
            return mismatch("durable_live_business_mismatch")
        if not capacity_ok:
            # This is a reproducible actual-current-run fault, not the separate fixed sample fingerprint.
            fingerprint=["actual-run:capacity-exceeded|inventory-after"]
            if inventory["reserved"]>br["body"]["reserved"]+quantity:
                fingerprint.append("actual-run:reservation-quantity-exceeded|inventory-after")
            return {**result,"qa_status":"FAIL","fingerprint":fingerprint}
        if (inventory["reserved"] == br["body"]["reserved"] + 2 * quantity
                and reserve_body["reused"] is False):
            return {**result,"qa_status":"FAIL",
                    "fingerprint":["actual-run:retry-idempotency-violation|reserve-retry"]}
        if inventory["reserved"]!=br["body"]["reserved"]+quantity or not reserve_body["reused"]:
            return mismatch("held_quantity_or_retry_mismatch")
        return {**result,"qa_status":"PASS"}
    except (KeyError,TypeError,ValueError,IndexError,AttributeError):
        return mismatch()
    except (OSError,TimeoutError,urllib.error.URLError):
        return {**result,"qa_status":"ERROR","error_code":"actual_run_evidence_unavailable"}
