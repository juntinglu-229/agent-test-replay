"""Independent stdlib verifier for a selected local synthetic evidence export.

Expected identities/digests must come from the selected job's separately
confirmed UI/receipt, not from the file being checked. This validates the
projection and external anchors, not a signature or the omitted raw result.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
from pathlib import Path

MAX_BYTES=32768
KIND="registered-synthetic-evidence-v1"


def require(condition,message):
    if not condition:raise ValueError(message)


def exact(obj,keys,description):
    require(type(obj) is dict and set(obj)==set(keys.split()),"invalid "+description+" schema")


def text(value,pattern,description):
    require(type(value) is str and re.fullmatch(pattern,value) is not None,"invalid "+description)


def integer(value,low,high,description):
    require(type(value) is int and low<=value<=high,"invalid "+description)


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def strict_load(raw):
    def unique(pairs):
        result={}
        for k,v in pairs:
            require(k not in result,"duplicate JSON key")
            result[k]=v
        return result
    require(type(raw) is bytes and 1<=len(raw)<=MAX_BYTES,"invalid evidence byte size")
    value=json.loads(raw.decode("utf-8"),object_pairs_hook=unique)
    require(raw==canonical(value)+b"\n","noncanonical evidence bytes")
    return value


def verify(raw,expected):
    b=strict_load(raw);exact(b,"schema_version kind payload payload_sha256","envelope")
    require(type(b["schema_version"]) is int and b["schema_version"]==1 and b["kind"]==KIND,"unsupported evidence version")
    p=b["payload"];exact(p,"scope job_id request_id_sha256 run_id source_config_sha256 source_result_sha256 config config_projection_sha256 workflow_id run_status units_observed expected_outcome_met qa execution","payload")
    require(p["scope"]=="local_synthetic_only","not local synthetic evidence")
    text(p["job_id"],r"[0-9a-f]{32}","job ID");text(p["request_id_sha256"],r"[0-9a-f]{64}","request ID SHA")
    text(p["run_id"],r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}","run ID")
    for h in ("source_config_sha256","source_result_sha256","config_projection_sha256"):text(p[h],r"[0-9a-f]{64}",h)
    text(b["payload_sha256"],r"[0-9a-f]{64}","payload SHA")
    require(digest(p)==b["payload_sha256"],"payload SHA mismatch")
    external={"job_id":p["job_id"],"request_sha256":p["request_id_sha256"],"run_id":p["run_id"],"config_sha256":p["source_config_sha256"],"result_sha256":p["source_result_sha256"],"payload_sha256":b["payload_sha256"]}
    require(type(expected) is dict and set(expected)==set(external),"external binding anchors required")
    require(all(type(expected[k]) is str and expected[k]==v for k,v in external.items()),"expected job/run/request/hash binding mismatch")
    c=p["config"];exact(c,"schema_version target mode limit quantity","fixed config projection")
    require(type(c["schema_version"]) is int and c["schema_version"]==1,"invalid config version")
    require(c["target"] in {"reservation_v1","order_inventory_v1"} and c["mode"] in {"normal","faulty"},"unsupported fixed target/mode")
    integer(c["limit"],1,8,"limit");integer(c["quantity"],1,c["limit"],"quantity")
    require(digest(c)==p["config_projection_sha256"],"config projection SHA mismatch")
    limit,qty=c["limit"],c["quantity"];order=c["target"]=="order_inventory_v1"
    workflow="configured-synthetic-order-inventory" if order else "configured-synthetic-reservation"
    contract="order-current-run-v1" if order else "p3-configured-current-run-v1"
    require(p["workflow_id"]==workflow,"workflow/target mismatch")
    integer(p["units_observed"],1,128,"observed units")
    require(type(p["expected_outcome_met"]) is bool,"invalid expected outcome type")
    q=p["qa"];exact(q,"contract_version status fingerprint business","QA")
    require(q["contract_version"]==contract and q["status"] in {"PASS","FAIL"},"QA contract/status mismatch")
    fps=q["fingerprint"];require(type(fps) is list and all(type(x) is str for x in fps) and len(set(fps))==len(fps),"invalid fingerprint list")
    business=q["business"]
    fingerprints=[]
    if not order:
        exact(business,"inventory retry_receipt_reused","reservation business summary");i=business["inventory"]
        exact(i,"capacity reserved available","inventory")
        for k in ("capacity","reserved","available"):integer(i[k],-128,128,k)
        reused=business["retry_receipt_reused"];require(type(reused) is bool,"invalid reused flag")
        require(i["capacity"]==limit and i["reserved"]==p["units_observed"] and i["available"]==limit-i["reserved"],"reservation inventory mismatch")
        if i["reserved"]>limit:
            fingerprints=["actual-run:capacity-exceeded|inventory-after"]
            if i["reserved"]>qty:fingerprints.append("actual-run:reservation-quantity-exceeded|inventory-after")
        elif i["reserved"]==2*qty and not reused:fingerprints=["actual-run:retry-idempotency-violation|reserve-retry"]
        else:require(i["reserved"]==qty and reused,"unsupported reservation outcome")
    else:
        exact(business,"stock orders ledger retry_receipt_reused","order business summary")
        stock=business["stock"];exact(stock,"initial_stock remaining_stock sold_units order_count ledger_credit","stock")
        for k in stock:integer(stock[k],-1024,1024,k)
        require(stock["initial_stock"]==limit and stock["sold_units"]==p["units_observed"] and stock["sold_units"]>=0 and stock["order_count"]>=0 and stock["ledger_credit"]>=0,"stock binding mismatch")
        orders,ledger=business["orders"],business["ledger"];require(type(orders) is list and type(ledger) is list and 1<=len(orders)<=16 and len(ledger)<=16,"invalid synthetic collections")
        ids=[];expected_ledger=[]
        for item in orders:
            exact(item,"order_id quantity charged","order")
            text(item["order_id"],r"o-[1-9][0-9]{0,5}","order identity")
            require(item["order_id"] not in ids,"duplicate order identity");ids.append(item["order_id"])
            integer(item["quantity"],qty,qty,"order quantity");integer(item["charged"],7*qty,7*qty,"order charge")
            expected_ledger.append({"order_id":item["order_id"],"charged":item["charged"]})
        for entry in ledger:
            exact(entry,"order_id charged","ledger entry");text(entry["order_id"],r"o-[1-9][0-9]{0,5}","ledger order identity");integer(entry["charged"],0,1024,"ledger charge")
        reused=business["retry_receipt_reused"];require(type(reused) is bool,"invalid reused flag")
        if stock["remaining_stock"]<0:fingerprints.append("order:negative-stock|checkout")
        if stock["remaining_stock"]+stock["sold_units"]!=limit or stock["sold_units"]!=sum(o["quantity"] for o in orders):fingerprints.append("order:stock-conservation|checkout")
        if stock["order_count"]!=len(orders) or ledger!=expected_ledger or stock["ledger_credit"]!=sum(o["charged"] for o in orders):fingerprints.append("order:ledger-reconciliation|checkout")
        if len(orders)!=1 or len(ledger)!=1 or stock["sold_units"]!=qty or stock["ledger_credit"]!=7*qty or not reused:fingerprints.append("order:retry-idempotency-violation|checkout")
    require(fps==fingerprints,"business fingerprint mismatch")
    actual_status="FAIL" if fingerprints else "PASS"
    require(q["status"]==actual_status and p["run_status"]==("SUCCEEDED" if actual_status=="PASS" else "BLOCKED"),"QA and run state mismatch")
    normal=c["mode"]=="normal"
    expected_outcome=(p["units_observed"]==qty*(1 if normal else 2) and q["status"]==("PASS" if normal else "FAIL"))
    require(p["expected_outcome_met"] is expected_outcome,"expectation summary mismatch")
    ex=p["execution"];exact(ex,"tasks attempt_count effect_count crash_http_status committed_units_before_retry receipt_before_retry stale_finish_rejected stale_effect_rejected","execution")
    keys=("policy","stock_before","checkout","stock_after") if order else ("policy","inventory_before","reserve","inventory_after")
    require(type(ex["tasks"]) is list and len(ex["tasks"])==4,"invalid task count")
    for i,t in enumerate(ex["tasks"]):
        exact(t,"task_key status attempt_count fence","task")
        count=2 if i==2 else 1
        require(t["task_key"]==keys[i] and t["status"]=="SUCCEEDED","task identity/status mismatch")
        integer(t["attempt_count"],count,count,"attempt count");integer(t["fence"],count,count,"task fence")
    integer(ex["attempt_count"],5,5,"total attempts");integer(ex["effect_count"],1,1,"effect count");integer(ex["crash_http_status"],503,503,"crash HTTP status")
    integer(ex["committed_units_before_retry"],qty,qty,"observed first committed units")
    require(ex["receipt_before_retry"]=="PREPARED" and ex["stale_finish_rejected"] is True and ex["stale_effect_rejected"] is True,"recovery summary mismatch")
    return {"verified":True,"job_id":p["job_id"],"run_id":p["run_id"],"target":c["target"],"qa":q["status"],"run_status":p["run_status"],"payload_sha256":b["payload_sha256"],
            "scope":"projection integrity and external identity binding; not source attestation or signature"}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("file",type=Path)
    for key in ("job","request-sha256","run","config-sha256","result-sha256","payload-sha256"):parser.add_argument("--expected-"+key,required=True)
    a=parser.parse_args()
    expected={"job_id":a.expected_job,"request_sha256":a.expected_request_sha256,"run_id":a.expected_run,"config_sha256":a.expected_config_sha256,"result_sha256":a.expected_result_sha256,"payload_sha256":a.expected_payload_sha256}
    try:
        require(a.file.is_file() and a.file.stat().st_size<=MAX_BYTES,"invalid input file size")
        print(json.dumps(verify(a.file.read_bytes(),expected),ensure_ascii=False))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        print(json.dumps({"verified":False,"error":"invalid_evidence_or_external_binding"}))
        raise SystemExit(1)


if __name__=="__main__":main()
