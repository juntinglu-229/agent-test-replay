"""Stage 1 negative controls against real known-good order runs."""
import copy
import http.client
import json
import sqlite3
from pathlib import Path
import pytest
from agent_reliability_poc.registered_targets import execute_registered, scenario, REGISTRY
from agent_reliability_poc.order_checker import evaluate_order, registered_digest
from agent_reliability_poc.order_target import OrderInventoryTarget, CONTRACT, SKU, PRICE
from agent_reliability_poc.store import Store, QA_CONTRACT


@pytest.fixture(scope="module")
def genuine_order(tmp_path_factory):
    p=tmp_path_factory.mktemp("registered-real-pass")/"run"
    result=execute_registered(scenario("order_inventory_v1","normal",8,3),p)
    assert result["expectation_met"] and result["qa"]["qa_status"]=="PASS"
    assert result["qa"]["observed"]["stock"]["ledger_credit"]==21
    assert result["stale_finish_rejected"] and result["stale_effect_rejected"]
    assert result["crash"]["return_code"]!=0 and result["committed_units_before_retry"]==3
    return p/"workflow.sqlite3",result


def copy_pending(db_path, result, dst):
    # Copy actual completed synthetic run into a disposable test fixture. Reopen
    # ONLY the copy's QA gate, preserving all tasks, attempts and effect evidence.
    src=sqlite3.connect(db_path);dest=sqlite3.connect(dst)
    try:
        src.backup(dest)
        dest.execute("DELETE FROM qa_result WHERE run_id=?",(result["run_id"],))
        dest.execute("UPDATE run SET status='QA_PENDING' WHERE run_id=?",(result["run_id"],));dest.commit()
    finally:src.close();dest.close()
    return Store(dst)


@pytest.mark.parametrize("mutation",["wrong_run","wrong_contract","old_p3","false_scope","wrong_call","bool_stock","bool_qty","fake_price","missing_ledger","duplicate_order","wrong_hash","wrong_target","fake_verdict","missing_observation"])
def test_real_valid_order_gate_rejects_mutation_then_accepts_original(genuine_order,tmp_path,mutation):
    db,result=genuine_order;store=copy_pending(db,result,tmp_path/"case.db");qa=copy.deepcopy(result["qa"]);rid=result["run_id"];contract=CONTRACT
    if mutation=="wrong_run":qa["run_id"]="other"
    elif mutation=="wrong_contract":contract=QA_CONTRACT
    elif mutation=="old_p3":contract="p3-configured-current-run-v1"
    elif mutation=="false_scope":qa["observed"]["scope"]="foreign"
    elif mutation=="wrong_call":qa["observed"]["call_id"]="foreign"
    elif mutation=="bool_stock":qa["observed"]["stock"]["order_count"]=True
    elif mutation=="bool_qty":qa["observed"]["orders"][0]["quantity"]=True
    elif mutation=="fake_price":qa["observed"]["ledger"][0]["charged"]=99
    elif mutation=="missing_ledger":del qa["observed"]["ledger"]
    elif mutation=="duplicate_order":qa["observed"]["orders"].append(copy.deepcopy(qa["observed"]["orders"][0]))
    elif mutation=="wrong_hash":qa["scenario_sha256"]="0"*64
    elif mutation=="wrong_target":qa["scenario"]["target"]="reservation_v1";qa["scenario_sha256"]=registered_digest(qa["scenario"])
    elif mutation=="fake_verdict":qa["binding_verified"]=1
    elif mutation=="missing_observation":del qa["observed"]
    with pytest.raises(RuntimeError):store.record_qa(rid,contract,"PASS",qa)
    assert store.get_run(rid)["status"]=="QA_PENDING"
    assert store.get_run(rid)["qa_results"]==[]
    store.record_qa(rid,CONTRACT,"PASS",result["qa"])
    assert store.get_run(rid)["status"]=="SUCCEEDED"
    with pytest.raises(RuntimeError):store.record_qa(rid,CONTRACT,"PASS",result["qa"])


@pytest.mark.parametrize("mutation",["stock_mismatch","ledger_mismatch","scope_mismatch","attempt_bool","bad_effect","bad_dependency","missing_order"])
def test_independent_order_checker_recomputes_not_flag_trust(genuine_order,mutation):
    db,result=genuine_order;store=Store(db);snapshot=store.get_run(result["run_id"]);snapshot["status"]="QA_PENDING"
    obs=copy.deepcopy(result["qa"]["observed"])
    assert evaluate_order(snapshot,result["scenario"],obs)["qa_status"]=="PASS"
    if mutation=="stock_mismatch":obs["stock"]["remaining_stock"]=4
    elif mutation=="ledger_mismatch":obs["ledger"][0]["charged"]=1
    elif mutation=="scope_mismatch":obs["scope"]="wrong"
    elif mutation=="attempt_bool":snapshot["attempts"][0]["fence"]=True
    elif mutation=="bad_effect":snapshot["effects"][0]["request"]["quantity"]=1
    elif mutation=="bad_dependency":next(t for t in snapshot["tasks"] if t["task_key"]=="checkout")["depends_on"]=[]
    elif mutation=="missing_order":obs["orders"]=[]
    verdict=evaluate_order(snapshot,result["scenario"],obs)
    assert verdict["qa_status"]!="PASS"
    if mutation=="ledger_mismatch":assert verdict["qa_status"]=="FAIL" and "order:ledger-reconciliation|checkout" in verdict["fingerprint"]


@pytest.mark.parametrize("update",[{"target":"unknown"},{"target":[]},{"url":"http://127.0.0.1:1"},{"command":"run"},{"quantity":True},{"limit":False},{"quantity":9},{"mode":"other"},{"schema_version":True}])
def test_closed_registry_rejects_before_evidence(tmp_path,update):
    cfg=scenario("order_inventory_v1","normal",8,3);cfg.update(update);out=tmp_path/"never"
    with pytest.raises(ValueError):execute_registered(cfg,out)
    assert not out.exists()
    assert set(REGISTRY)=={"reservation_v1","order_inventory_v1"}


def call(target,method,path,body=None,headers=None):
    from urllib.parse import urlsplit
    u=urlsplit(target.base_url);c=http.client.HTTPConnection(u.hostname,u.port,timeout=3)
    hd={"X-ATR-Run-Scope":"scope","X-Agent-Tool-Call-ID":"checkout-scope"}
    if body is not None:hd["Content-Type"]="application/json";body=json.dumps(body).encode() if not isinstance(body,bytes) else body
    hd.update(headers or {})
    try:
        c.request(method,path,body,hd);r=c.getresponse();return r.status,json.loads(r.read())
    finally:c.close()


def test_order_target_rejects_untrusted_inputs_and_changed_payload_without_effects():
    t=OrderInventoryTarget("normal",8)
    b={"sku":SKU,"quantity":3,"unit_price":PRICE}
    try:
        import socket,time
        # Malicious Host/Origin/scope must be rejected before reading a declared
        # body. On Windows an actively sending client may receive a fail-closed
        # connection abort instead of the status when unread bytes are discarded.
        # Header-only proves the exact response; complete finite-body probes
        # additionally prove zero target side effects independently over HTTP.
        early=[({"Host":"evil.example"},403),({"Origin":"http://evil.example"},403),
               ({"X-ATR-Run-Scope":"bad scope"},400)]
        for overrides,code in early:
            port=t.server.server_port;raw_body=json.dumps(b).encode()
            headers={"Host":f"127.0.0.1:{port}","X-ATR-Run-Scope":"scope","X-Agent-Tool-Call-ID":"checkout-scope",
                     "Content-Type":"application/json","Content-Length":str(len(raw_body))}
            headers.update(overrides)
            with socket.create_connection(("127.0.0.1",port),timeout=3) as wire:
                wire.settimeout(3);started=time.monotonic()
                request="POST /normal/checkout HTTP/1.1\r\n"+"\r\n".join(k+":"+v for k,v in headers.items())+"\r\n\r\n"
                wire.sendall(request.encode())
                assert wire.recv(4096).split(b"\r\n",1)[0].split()[1]==str(code).encode() and time.monotonic()-started<1.8
            try:
                assert call(t,"POST","/normal/checkout",b,overrides)[0]==code
            except (ConnectionAbortedError,ConnectionResetError) as exc:
                assert getattr(exc,"winerror",None) in (10053,10054)
            assert t.scopes=={}
            assert call(t,"GET","/normal/stock")[1]["sold_units"]==0
            assert call(t,"GET","/normal/orders")[1]["orders"]==[]
            assert call(t,"GET","/normal/ledger")[1]["entries"]==[] and t.scopes=={}
        # These paths have read the declared JSON body. Exact status remains
        # mandatory, with no accepted transport abort.
        for overrides,body,code in [({"X-Agent-Tool-Call-ID":"checkout-other"},b,422),
            ({},{"sku":SKU,"quantity":True,"unit_price":PRICE},422),
            ({},b'{"sku":"synthetic-order-stock","quantity":2,"quantity":3,"unit_price":7}',400)]:
            assert call(t,"POST","/normal/checkout",body,overrides)[0]==code
            assert t.scopes=={}
        assert call(t,"GET","/normal/unknown")[0]==404 and t.scopes=={}
        assert call(t,"POST","/normal/checkout",b)[0]==503
        assert call(t,"POST","/normal/checkout",{**b,"quantity":2})[0]==409
        assert call(t,"POST","/normal/checkout",b)[0]==200
        assert call(t,"GET","/normal/stock")[1]["sold_units"]==3
        assert len(call(t,"GET","/normal/orders")[1]["orders"])==1
        assert len(call(t,"GET","/normal/ledger")[1]["entries"])==1
        assert call(t,"GET","/normal/stock",headers={"X-ATR-Run-Scope":"other","X-Agent-Tool-Call-ID":"read-other"})[1]["sold_units"]==0
        assert len(t.scopes)==1
    finally:t.close()


def test_live_fault_below_capacity_and_negative_stock(tmp_path):
    for limit,qty in [(8,3),(1,1)]:
        result=execute_registered(scenario("order_inventory_v1","faulty",limit,qty),tmp_path/f"fault-{limit}")
        qa=result["qa"];assert result["expectation_met"] and qa["qa_status"]=="FAIL"
        assert result["stale_finish_rejected"] and result["stale_effect_rejected"]
        assert qa["observed"]["stock"]["sold_units"]==2*qty
        assert qa["observed"]["stock"]["ledger_credit"]==2*qty*PRICE
        expected=["order:retry-idempotency-violation|checkout"]
        if limit==1:expected.insert(0,"order:negative-stock|checkout")
        assert qa["fingerprint"]==expected


def test_synthetic_fault_bounded_after_one_duplicate():
    t=OrderInventoryTarget("faulty",8)
    b={"sku":SKU,"quantity":3,"unit_price":PRICE}
    try:
        assert call(t,"POST","/faulty/checkout",b)[0]==503
        assert call(t,"POST","/faulty/checkout",b)[0]==201
        assert call(t,"POST","/faulty/checkout",b)[0]==409
        assert call(t,"GET","/faulty/stock")[1]["sold_units"]==6
        assert len(call(t,"GET","/faulty/ledger")[1]["entries"])==2
    finally:t.close()


def test_order_contract_cannot_pass_legacy_workflow_or_premature_run(tmp_path):
    st=Store(tmp_path/"incomplete.db")
    task={"task_key":"policy","kind":"policy_check","depends_on":[],"input":{}}
    rid=st.create_run("configured-synthetic-order-inventory","1",[task])
    with pytest.raises(RuntimeError):st.record_qa(rid,CONTRACT,"PASS",{"run_id":rid})
    rid=st.create_run("legacy-test","1",[task]);claim=st.claim_task("synthetic",run_id=rid,lease_seconds=2)
    assert st.finish_task("synthetic",claim["task_id"],claim["fence"],{})
    assert st.get_run(rid)["status"]=="QA_PENDING"
    with pytest.raises(RuntimeError):st.record_qa(rid,CONTRACT,"PASS",{"run_id":rid})
    assert st.get_run(rid)["status"]=="QA_PENDING"


@pytest.mark.parametrize("mutation",["bad_workflow_version","missing_worker","zero_attempt_end","effect_time_reversed"])
def test_review_real_baseline_bad_identity_and_time_never_pass(genuine_order,mutation):
    db,result=genuine_order;st=Store(db);snapshot=st.get_run(result["run_id"]);snapshot["status"]="QA_PENDING"
    assert evaluate_order(snapshot,result["scenario"],result["qa"]["observed"])["qa_status"]=="PASS"
    checkout=next(t for t in snapshot["tasks"] if t["task_key"]=="checkout")
    attempts=sorted([a for a in snapshot["attempts"] if a["task_id"]==checkout["task_id"]],key=lambda a:a["attempt_no"])
    if mutation=="bad_workflow_version":snapshot["workflow_version"]="999"
    elif mutation=="missing_worker":attempts[1]["worker_id"]=None
    elif mutation=="zero_attempt_end":attempts[0]["ended_at"]=0
    else:snapshot["effects"][0]["created_at"]=999999999999;snapshot["effects"][0]["updated_at"]=0
    assert evaluate_order(snapshot,result["scenario"],result["qa"]["observed"])["qa_status"]=="UNKNOWN"


def test_real_ambiguous_order_503_without_kill_is_not_committed(tmp_path):
    from agent_reliability_poc.order_target import make_order_tasks,WORKFLOW
    from agent_reliability_poc.runner import _run_worker
    cfg=scenario("order_inventory_v1","normal",8,3)
    target=OrderInventoryTarget("normal",8);db=tmp_path/"aborted.db";st=Store(db)
    try:
        specs=make_order_tasks(cfg,target.base_url,registered_digest(cfg));rid=st.create_run(WORKFLOW,"1",specs)
        for key in ("policy","stock_before"):
            assert _run_worker(db,rid,"before-"+key,key,1.0)["return_code"]==0
        res=_run_worker(db,rid,"surviving-503","checkout",1.0)
        assert res["return_code"]!=0
        snapshot=st.get_run(rid);assert snapshot["status"]=="FAILED"
        assert len(snapshot["effects"])==1 and snapshot["effects"][0]["state"]=="PREPARED" and snapshot["effects"][0]["result"] is None
        scope=next(t["input"]["scope"] for t in snapshot["tasks"] if t["task_key"]=="checkout")
        # The actual target had committed despite the failed response. Terminal failure
        # must not be silently promoted or retried by claiming the old task.
        assert target.scopes[scope]["sold"]==3
        assert st.claim_task("no-retry",run_id=rid,task_key="checkout",lease_seconds=1.0) is None
    finally:target.close()


@pytest.mark.parametrize("mutation",["workflow_version","blank_worker","zero_time","reversed_effect_time"])
def test_review_transactional_gate_rejects_durable_negative(genuine_order,tmp_path,mutation):
    db,result=genuine_order;dest=tmp_path/"bad-durable.db";st=copy_pending(db,result,dest);rid=result["run_id"]
    checkout=next(t for t in result["tasks"] if t["task_key"]=="checkout")
    conn=sqlite3.connect(dest)
    try:
        # This is a disposable copy; the genuine original stays frozen.
        if mutation=="workflow_version":
            conn.execute("INSERT INTO workflow SELECT workflow_id,'999',definition_json,created_at FROM workflow WHERE workflow_id=? AND version='1'",(result["workflow_id"],))
            conn.execute("UPDATE run SET workflow_version='999' WHERE run_id=?",(rid,))
        elif mutation=="blank_worker":conn.execute("UPDATE attempt SET worker_id='' WHERE task_id=? AND attempt_no=2",(checkout["task_id"],))
        elif mutation=="zero_time":conn.execute("UPDATE attempt SET ended_at=0 WHERE task_id=? AND attempt_no=1",(checkout["task_id"],))
        else:conn.execute("UPDATE effect SET created_at=999999999999,updated_at=0 WHERE run_id=?",(rid,))
        conn.commit()
    finally:conn.close()
    with pytest.raises(RuntimeError):st.record_qa(rid,CONTRACT,"PASS",result["qa"])
    assert st.get_run(rid)["status"]=="QA_PENDING"
    # Isolated clean copy proves that the same actual QA legitimately passes.
    good=copy_pending(db,result,tmp_path/"good.db")
    good.record_qa(rid,CONTRACT,"PASS",result["qa"])
    assert good.get_run(rid)["status"]=="SUCCEEDED"
