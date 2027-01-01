"""Independent order checker: query the current live scope, then verify durable bindings."""
from __future__ import annotations
import hashlib
import json
import math
import re
from .order_target import WORKFLOW, CONTRACT, PRICE, SKU, TASK_KEYS, make_order_tasks, validate_order_response

FIELDS={"schema_version","target","name","mode","limit","quantity"}
TARGET_IDS=("reservation_v1","order_inventory_v1")


def canonical(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),sort_keys=True)


def validate_registered_scenario(value):
    if type(value) is not dict or set(value)!=FIELDS:
        raise ValueError("registered scenario fields invalid")
    if type(value["schema_version"]) is not int or value["schema_version"]!=1 or type(value["target"]) is not str or value["target"] not in TARGET_IDS:
        raise ValueError("unregistered target or version")
    if (type(value["name"]) is not str or not 1<=len(value["name"])<=50
            or any(not c.isprintable() or c in "<>/" or c==chr(92) for c in value["name"])):
        raise ValueError("invalid scenario name")
    if type(value["mode"]) is not str or value["mode"] not in {"normal","faulty"}:
        raise ValueError("invalid scenario mode")
    if type(value["limit"]) is not int or type(value["quantity"]) is not int or not 1<=value["quantity"]<=value["limit"]<=8:
        raise ValueError("invalid registered capacity or quantity")
    return {k:value[k] for k in ("schema_version","target","name","mode","limit","quantity")}


def registered_digest(config):
    return hashlib.sha256(canonical(validate_registered_scenario(config)).encode()).hexdigest()


def _same(a,b):
    return canonical(a)==canonical(b)


def _require(condition, code):
    if not condition:raise ValueError(code)


def _timestamp(x):
    return type(x) in {int,float} and 0 < x <= 1e12 and math.isfinite(x)


def _nonempty(x):
    return type(x) is str and bool(x.strip())


def evaluate_order(snapshot, config, observed):
    """Pure recomputation; data inconsistencies are UNKNOWN, not simulated passes."""
    try:
        cfg=validate_registered_scenario(config);digest=registered_digest(cfg)
        _require(cfg["target"]=="order_inventory_v1" and snapshot["workflow_id"]==WORKFLOW and snapshot["workflow_version"]=="1" and snapshot["status"]=="QA_PENDING","workflow_or_state_mismatch")
        _require(type(observed) is dict and set(observed)=={"scope","call_id","stock","orders","ledger"},"observations_missing")
        tasks=snapshot["tasks"];rows={t["task_key"]:t for t in tasks}
        _require(len(tasks)==len(rows)==4 and set(rows)==set(TASK_KEYS),"unexpected_task_set")
        i=rows["checkout"]["input"];scope=i["scope"];call=i["tool_call_id"]
        expected=make_order_tasks(cfg,i["base_url"],digest,scope)
        checkout_attempts=None
        for spec in expected:
            row=rows[spec["task_key"]]
            _require(row["kind"]==spec["kind"] and _same(row["depends_on"],spec["depends_on"]) and _same(row["input"],spec["input"]),"task_binding_mismatch")
            _require(row["run_id"]==snapshot["run_id"] and row["status"]=="SUCCEEDED","task_run_mismatch")
            cnt=2 if row["task_key"]=="checkout" else 1
            at=sorted([a for a in snapshot["attempts"] if a["task_id"]==row["task_id"]],key=lambda a:a["attempt_no"])
            _require(len(at)==cnt and type(row["attempt_count"]) is int and row["attempt_count"]==cnt and type(row["fence"]) is int and row["fence"]==cnt,"attempt_count_mismatch")
            _require([a["attempt_no"] for a in at]==list(range(1,cnt+1)) and [a["fence"] for a in at]==list(range(1,cnt+1))
                     and all(type(a["fence"]) is int and type(a["attempt_no"]) is int for a in at)
                     and [a["status"] for a in at]==["LEASE_EXPIRED"]*(cnt-1)+["SUCCEEDED"]
                     and all(a["result"] is None for a in at[:-1]) and _same(at[-1]["result"],row["result"]),"attempt_evidence_mismatch")
            _require(all(_nonempty(a["worker_id"]) and _nonempty(a["attempt_id"]) and _timestamp(a["started_at"])
                         and _timestamp(a["ended_at"]) and a["started_at"]<=a["ended_at"] for a in at),"invalid_attempt_identity_or_time")
            if cnt==2:
                _require(at[0]["worker_id"]!=at[1]["worker_id"] and at[0]["ended_at"]<=at[1]["started_at"],"takeover_evidence_mismatch")
                checkout_attempts=at
        _require(len(snapshot["attempts"])==5 and len({a["attempt_id"] for a in snapshot["attempts"]})==5,"extra_or_duplicate_attempts")
        _require(observed["scope"]==scope and observed["call_id"]==call,"live_identity_mismatch")
        limit,qty=cfg["limit"],cfg["quantity"];pol=rows["policy"]["result"]
        _require(_same(pol,{"allowed":True,"stock":limit,"quantity":qty,"unit_price":PRICE}),"policy_mismatch")
        before=rows["stock_before"]["result"];after=rows["stock_after"]["result"];receipt=rows["checkout"]["result"]
        validate_order_response("order_stock_read",{},before);validate_order_response("order_stock_read",{},after)
        validate_order_response("order_commit",i,receipt)
        _require(_same(before["body"],{"sku":SKU,"initial_stock":limit,"remaining_stock":limit,"sold_units":0,"order_count":0,"ledger_credit":0}),"nonempty_initial_stock")
        _require(_same(after["body"],observed["stock"]) and observed["stock"]["initial_stock"]==limit,"durable_live_stock_mismatch")
        eff=snapshot["effects"]
        _require(len(eff)==1,"effect_count_mismatch")
        e=eff[0]
        _require(e["run_id"]==snapshot["run_id"] and e["task_id"]==rows["checkout"]["task_id"] and e["idempotency_key"]==call
                 and e["state"]=="COMMITTED" and _same(e["request"],{"mode":cfg["mode"],"sku":SKU,"quantity":qty,"unit_price":PRICE})
                 and _same(e["result"],receipt),"effect_binding_mismatch")
        first,second=checkout_attempts
        _require(_timestamp(e["created_at"]) and _timestamp(e["updated_at"])
                 and first["started_at"]<=e["created_at"]<=first["ended_at"]<=second["started_at"]<=e["updated_at"]<=second["ended_at"],
                 "effect_time_outside_takeover_window")
        orders,ledger=observed["orders"],observed["ledger"]
        _require(type(orders) is list and type(ledger) is list and 1<=len(orders)<=16 and len(ledger)<=16,"invalid_live_collections")
        ids=[];expected_ledger=[]
        for o in orders:
            oid=o["order_id"]
            _require(type(oid) is str and re.fullmatch(r"o-[1-9][0-9]*",oid) is not None and oid not in ids,"invalid_order_identity")
            _require(_same(o,{"order_id":oid,"sku":SKU,"quantity":qty,"unit_price":PRICE,"charged":PRICE*qty,"status":"confirmed","tool_call_id":call}),"live_order_mismatch")
            ids.append(oid);expected_ledger.append({"order_id":oid,"tool_call_id":call,"charged":PRICE*qty})
        _require(receipt["body"]["order_id"] in ids,"receipt_not_in_live_orders")
        stock=observed["stock"]
        # Evaluate independent business predicates, not configured mode labels.
        fingerprint=[]
        if stock["remaining_stock"]<0:fingerprint.append("order:negative-stock|checkout")
        if stock["remaining_stock"]+stock["sold_units"]!=limit or stock["sold_units"]!=sum(o["quantity"] for o in orders):
            fingerprint.append("order:stock-conservation|checkout")
        if stock["order_count"]!=len(orders) or not _same(ledger,expected_ledger) or stock["ledger_credit"]!=sum(o["charged"] for o in orders):
            fingerprint.append("order:ledger-reconciliation|checkout")
        if len(orders)!=1 or len(ledger)!=1 or stock["sold_units"]!=qty or stock["ledger_credit"]!=PRICE*qty or receipt["body"]["reused"] is not True or receipt["http_status"]!=200:
            fingerprint.append("order:retry-idempotency-violation|checkout")
        return {"qa_status":"FAIL" if fingerprint else "PASS","fingerprint":fingerprint,"binding_verified":True}
    except (KeyError,TypeError,ValueError,AttributeError,IndexError) as exc:
        return {"qa_status":"UNKNOWN","fingerprint":[],"binding_verified":False,"error_code":str(exc)[:100]}


def check_order_run(snapshot,config):
    """Independent read-only actual HTTP queries: never call the mutation endpoint."""
    from .worker import _local_request
    try:
        row=next(x for x in snapshot["tasks"] if x["task_key"]=="checkout")
        i=row["input"];scope=i["scope"];call=i["tool_call_id"]
        # Revalidate fixed loopback origin and same run task contract before external read.
        expected=make_order_tasks(config,i["base_url"],registered_digest(config),scope)
        _require(_same(i,next(t["input"] for t in expected if t["task_key"]=="checkout")),"invalid_query_binding")
        observed={"scope":scope,"call_id":call}
        for key,path in [("stock","/stock"),("orders","/orders"),("ledger","/ledger")]:
            response=_local_request(i["base_url"],i["mode"],path,"GET",scope,f"qa-{key}-{scope}")
            _require(response["http_status"]==200,"independent_read_failed")
            if key=="stock":observed[key]=response["body"]
            else:
                expected_key="orders" if key=="orders" else "entries"
                _require(set(response["body"])=={expected_key},"invalid_independent_response")
                observed[key]=response["body"][expected_key]
        verdict=evaluate_order(snapshot,config,observed)
    except Exception as exc:
        observed={};verdict={"qa_status":"ERROR","fingerprint":[],"binding_verified":False,"error_code":type(exc).__name__}
    return {"run_id":snapshot["run_id"],"contract_version":CONTRACT,"scenario":config,"scenario_sha256":registered_digest(config),
            "observed":observed,**verdict}


def validate_order_pass(db,run_id,contract,result):
    try:
        if contract!=CONTRACT or set(result)!={"run_id","contract_version","scenario","scenario_sha256","observed","qa_status","fingerprint","binding_verified"}:return False
        if result["run_id"]!=run_id or result["contract_version"]!=contract or result["scenario_sha256"]!=registered_digest(result["scenario"]):return False
        run=db.execute("SELECT * FROM run WHERE run_id=?",(run_id,)).fetchone()
        tasks=[{**dict(t),"input":json.loads(t["input_json"]),"depends_on":json.loads(t["depends_on_json"]),"result":json.loads(t["result_json"])} for t in db.execute("SELECT * FROM task WHERE run_id=?",(run_id,))]
        attempts=[{**dict(a),"result":json.loads(a["result_json"]) if a["result_json"] is not None else None} for a in db.execute("SELECT a.* FROM attempt a JOIN task t ON t.task_id=a.task_id WHERE t.run_id=?",(run_id,))]
        effects=[{**dict(e),"request":json.loads(e["request_json"]),"result":json.loads(e["result_json"])} for e in db.execute("SELECT * FROM effect WHERE run_id=?",(run_id,))]
        actual=evaluate_order({**dict(run),"tasks":tasks,"attempts":attempts,"effects":effects},result["scenario"],result["observed"])
        return _same(actual,{"qa_status":"PASS","fingerprint":[],"binding_verified":True}) and all(_same(result[k],v) for k,v in actual.items())
    except (KeyError,TypeError,ValueError,AttributeError,IndexError):return False
