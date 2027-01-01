"""Bounded public-safe projection of an already validated registered run.

The source raw-result/config hashes are provenance supplied by the verified
local queue. The exported projection intentionally omits free-text names,
raw logs, target URLs, local paths, worker/process identifiers and scopes.
"""
from __future__ import annotations
import hashlib
import json
import re
from .order_checker import validate_registered_scenario,registered_digest
from .registered_targets import REGISTRY

KIND="registered-synthetic-evidence-v1"
HASH=re.compile(r"[0-9a-f]{64}")
REQUEST=re.compile(r"[A-Za-z0-9_-]{16,80}")
JOB=re.compile(r"[0-9a-f]{32}")
RUN=re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
RES_FPS={"actual-run:capacity-exceeded|inventory-after","actual-run:reservation-quantity-exceeded|inventory-after","actual-run:retry-idempotency-violation|reserve-retry"}
ORDER_FPS={"order:negative-stock|checkout","order:stock-conservation|checkout","order:ledger-reconciliation|checkout","order:retry-idempotency-violation|checkout"}


def canonical_bytes(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _require(condition,code):
    if not condition:raise ValueError(code)


def _integers(source,keys):
    values={k:source[k] for k in keys}
    _require(all(type(v) is int for v in values.values()),"invalid numeric projection")
    return values


def build_bundle(row,result):
    """Called only after current queue/result bytes and workflow DB were checked."""
    cfg=validate_registered_scenario(result["scenario"])
    a=REGISTRY[cfg["target"]]
    qa=result["qa"]
    _require(JOB.fullmatch(row["id"]) and REQUEST.fullmatch(row["request_id"]) and RUN.fullmatch(row["run_id"]),"invalid bound identity")
    _require(HASH.fullmatch(row["scenario_sha256"]) and HASH.fullmatch(row["result_sha256"]),"invalid bound digest")
    _require(result["run_id"]==qa["run_id"]==row["run_id"] and result["registry_scenario_sha256"]==row["scenario_sha256"]==registered_digest(cfg),"run/config mismatch")
    status=qa["qa_status"]
    _require(status in {"PASS","FAIL"} and row["state"]==result["run_status"]==("SUCCEEDED" if status=="PASS" else "BLOCKED"),"unconfirmed terminal state")
    _require(qa["contract_version"]==a.qa_contract and result["workflow_id"]==a.workflow_id,"invalid QA contract")
    fixed={k:cfg[k] for k in ("schema_version","target","mode","limit","quantity")}
    actual=qa if cfg["target"]=="order_inventory_v1" else qa["checks"]["actual_run_evidence"]
    allowed=ORDER_FPS if cfg["target"]=="order_inventory_v1" else RES_FPS
    fps=actual.get("fingerprint",[])
    _require(type(fps) is list and len(fps)==len(set(fps)) and all(type(x) is str and x in allowed for x in fps),"invalid fingerprint")
    _require((status=="PASS")== (not fps),"QA status/fingerprint mismatch")
    tasks=[]
    original={t["task_key"]:t for t in result["tasks"]}
    _require(len(original)==len(result["tasks"])==4 and set(original)==set(a.task_keys),"invalid task projection")
    commit_key=a.task_keys[2]
    for key in a.task_keys:
        item=original[key];cnt=2 if key==commit_key else 1
        _require(item["status"]=="SUCCEEDED" and type(item["attempt_count"]) is int and type(item["fence"]) is int and item["attempt_count"]==item["fence"]==cnt,"invalid task trace")
        tasks.append({"task_key":key,"status":item["status"],"attempt_count":cnt,"fence":cnt})
    receipt=original[commit_key]["result"]
    _require(type(receipt["http_status"]) is int and receipt["http_status"] in {200,201} and type(receipt["body"]["reused"]) is bool,"invalid receipt")
    observed=actual["observed"]
    if cfg["target"]=="reservation_v1":
        business={"inventory":_integers(observed["inventory"],("capacity","reserved","available")),
                  "retry_receipt_reused":receipt["body"]["reused"]}
    else:
        stock=_integers(observed["stock"],("initial_stock","remaining_stock","sold_units","order_count","ledger_credit"))
        def order_projection(item,fields):
            oid=item["order_id"]
            _require(type(oid) is str and re.fullmatch(r"o-[1-9][0-9]*",oid) and len(oid)<=8,"invalid synthetic order identity")
            return {"order_id":oid,**_integers(item,fields)}
        orders=[order_projection(o,("quantity","charged")) for o in observed["orders"]]
        ledger=[order_projection(x,("charged",)) for x in observed["ledger"]]
        _require(len(orders)<=16 and len(ledger)<=16,"oversized synthetic records")
        business={"stock":stock,"orders":orders,"ledger":ledger,"retry_receipt_reused":receipt["body"]["reused"]}
    _require(type(result["units_observed"]) is int and type(result["expectation_met"]) is bool,"invalid outcome")
    _require(len(result["attempts"])==5 and len(result["effects"])==1 and result["effects"][0]["state"]=="COMMITTED","unexpected trace count")
    _require(type(result["crash"]["return_code"]) is int and result["crash"]["return_code"]!=0 and result["crash"]["marker"]["status"]==503,"unexpected interruption")
    _require(type(result["committed_units_before_retry"]) is int and result["committed_units_before_retry"]==cfg["quantity"] and result["receipt_before_retry"]=="PREPARED","missing actual intermediate state")
    _require(result["stale_finish_rejected"] is True and result["stale_effect_rejected"] is True,"stale write not rejected")
    payload={"scope":"local_synthetic_only","job_id":row["id"],"request_id_sha256":hashlib.sha256(row["request_id"].encode("ascii")).hexdigest(),"run_id":row["run_id"],
             "source_config_sha256":row["scenario_sha256"],"source_result_sha256":row["result_sha256"],
             "config":fixed,"config_projection_sha256":digest(fixed),"workflow_id":a.workflow_id,"run_status":result["run_status"],
             "units_observed":result["units_observed"],"expected_outcome_met":result["expectation_met"],
             "qa":{"contract_version":a.qa_contract,"status":status,"fingerprint":fps,"business":business},
             "execution":{"tasks":tasks,"attempt_count":5,"effect_count":1,"crash_http_status":503,
                          "committed_units_before_retry":result["committed_units_before_retry"],"receipt_before_retry":"PREPARED",
                          "stale_finish_rejected":True,"stale_effect_rejected":True}}
    return {"schema_version":1,"kind":KIND,"payload":payload,"payload_sha256":digest(payload)}
