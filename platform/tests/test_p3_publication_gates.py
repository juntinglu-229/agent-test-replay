import json,sqlite3,time,threading,socket,http.client
from copy import deepcopy
from pathlib import Path
import pytest,httpx
from agent_reliability_poc.store import Store,QA_CONTRACT
from agent_reliability_poc.p3_config import EXPECTED_INVARIANTS,scenario_sha256,canonical_scenario
from agent_reliability_poc.p3_workbench import JobQueue,create_server
from agent_reliability_poc.p3_target import ConfiguredReservationTarget
from test_qa_gate_valid_fixture import valid_gate_fixture
from test_p3_target import request

SCENARIO={"schema_version":1,"name":"publication-control","mode":"normal","capacity":1,"quantity":1,"invariants":list(EXPECTED_INVARIANTS)}
P3="p3-configured-current-run-v1"

@pytest.mark.parametrize("variant",["old_contract","bool_quantity","bool_inventory","bool_fence","bool_effect_count","wrong_scope","wrong_hash","wrong_mode","missing_checker"])
def test_p3_valid_four_task_fixture_rejects_wrong_contract_or_mutation(tmp_path,variant):
    with Store(tmp_path/"qa.sqlite3") as store:
        rid,old=valid_gate_fixture(store,scenario=SCENARIO);digest=scenario_sha256(SCENARIO)
        actual=deepcopy(old["checks"]["actual_run_evidence"]);actual.update(scenario_binding_verified=True,scenario_sha256=digest)
        qa={"run_id":rid,"scenario_sha256":digest,"scenario":SCENARIO,"contract_version":P3,"qa_status":"PASS","checks":{"actual_run_evidence":actual}}
        bad=deepcopy(qa);obs=bad["checks"]["actual_run_evidence"]["observed"];contract=P3
        if variant=="old_contract":bad=old;contract=QA_CONTRACT
        elif variant=="bool_quantity":obs["reservation"]["quantity"]=True
        elif variant=="bool_inventory":obs["inventory"]["reserved"]=True
        elif variant=="bool_fence":obs["attempt_fences"][0]=True
        elif variant=="bool_effect_count":obs["effect_count_for_reserve"]=True
        elif variant=="wrong_scope":obs["scope"]="foreign"
        elif variant=="wrong_hash":bad["scenario_sha256"]="0"*64
        elif variant=="wrong_mode":bad["scenario"]["mode"]="faulty";bad["scenario_sha256"]=scenario_sha256(bad["scenario"])
        elif variant=="missing_checker":bad["checks"]={"fixed_sample_replay":{"qa_status":"PASS"}}
        with pytest.raises(RuntimeError):store.record_qa(rid,contract,"PASS",bad)
        assert store.get_run(rid)["status"]=="QA_PENDING"
        assert store.record_qa(rid,P3,"PASS",qa) and store.get_run(rid)["status"]=="SUCCEEDED"


def test_p3_queue_tamper_detected_before_target_execution(tmp_path,monkeypatch):
    import agent_reliability_poc.p3_workbench as mod
    root=tmp_path/"queue";q=JobQueue(root);q.close();i="b"*32;calls=[]
    monkeypatch.setattr(mod,"run_configured_case",lambda *a,**k:calls.append(True))
    altered={**SCENARIO,"name":"changed"}
    with sqlite3.connect(root/"queue.sqlite3") as db:db.execute("INSERT INTO job VALUES(?,?,?,?,?,?,?,NULL)",(i,"tampered-request-id",canonical_scenario(altered).decode(),scenario_sha256(SCENARIO),"QUEUED",time.time(),time.time()))
    q=JobQueue(root)
    try:
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            j=q.get(i)
            if j["state"]=="ERROR":break
            time.sleep(.05)
        assert j["state"]=="ERROR" and not j["evidence_available"] and calls==[] and not (root/i).exists()
    finally:q.close()


def test_target_invalid_scope_origin_and_conflicting_idempotency_no_extra_effect():
    t=ConfiguredReservationTarget("normal",2);url=t.base_url+"/normal/reservations";body={"sku":"synthetic-slot","quantity":1}
    try:
        assert request(url,"bad scope","call",body)[0]==400
        assert request(url,"valid-scope","call",body,{"Origin":"https://attacker.invalid"})[0]==403
        assert request(url,"valid-scope","call",{"sku":"synthetic-slot","quantity":True})[0]==422
        assert t.scopes=={}
        assert request(url,"valid-scope","call",body)[0]==503
        assert request(url,"valid-scope","call",{**body,"quantity":2})[0]==409
        assert request(url,"valid-scope","call",body)[0]==200
        assert len(t.scopes["valid-scope"]["reservations"])==1
    finally:t.close()


def test_target_partial_body_timeout_and_unknown_host_no_effect():
    t=ConfiguredReservationTarget("normal",2);port=t.server.server_port
    try:
        with socket.create_connection(("127.0.0.1",port),timeout=5) as c:
            c.settimeout(5);start=time.monotonic();c.sendall((f"POST /normal/reservations HTTP/1.1\r\nHost:127.0.0.1:{port}\r\nContent-Type:application/json\r\nContent-Length:512\r\nX-ATR-Run-Scope: valid-scope\r\nX-Agent-Tool-Call-ID: call\r\n\r\n{{").encode());data=c.recv(4096);elapsed=time.monotonic()-start
            assert b"400" in data.split(b"\r\n",1)[0] and 1.5<=elapsed<4.5
        assert t.scopes=={}
        h=http.client.HTTPConnection("127.0.0.1",port,timeout=3);h.request("GET","/unknown",headers={"Host":"bad.invalid"});r=h.getresponse();assert r.status==403;r.read();h.close()
    finally:t.close()


def test_workbench_unknown_route_host_and_duplicate_json_no_job(tmp_path):
    s=create_server(tmp_path/"q",0);t=threading.Thread(target=s.serve_forever,daemon=True);t.start();base=f"http://127.0.0.1:{s.server_port}"
    try:
        with httpx.Client(base_url=base,trust_env=False,timeout=3) as c:
            assert c.get("/unknown",headers={"Host":"bad.invalid"}).status_code==403
            assert c.get("/unknown").status_code==404
            body=b'{"request_id":"duplicate-request-id","request_id":"different-request-id","scenario":{}}'
            assert c.post("/api/jobs",headers={"Origin":base,"Content-Type":"application/json"},content=body).status_code==400
            assert c.get("/api/jobs").json()["jobs"]==[]
    finally:s.shutdown();s.server_close();s.jobs.close();t.join()
