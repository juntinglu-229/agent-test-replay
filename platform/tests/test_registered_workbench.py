"""Actual loopback registered panel and same-job evidence controls."""
import json
import sqlite3
import socket
import threading
import time
from pathlib import Path
import httpx
import hashlib
import pytest
from agent_reliability_poc.p3_workbench import JobQueue
from agent_reliability_poc.registered_workbench import RegisteredJobQueue, create_registered_server, MODE
from agent_reliability_poc.registered_targets import scenario
from agent_reliability_poc.order_checker import canonical, registered_digest


@pytest.fixture
def live(tmp_path):
    root=tmp_path/"registered"
    server=create_registered_server(root,0)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f"http://127.0.0.1:{server.server_port}"
    with httpx.Client(base_url=base,trust_env=False,timeout=5) as client:
        yield root,base,client,server
    server.shutdown();server.server_close();server.jobs.close();thread.join(5)


def wait(client,job_id):
    until=time.monotonic()+30
    while time.monotonic()<until:
        response=client.get("/api/jobs/"+job_id);assert response.status_code==200
        j=response.json()
        if j["state"] in {"SUCCEEDED","BLOCKED","ERROR","INTERRUPTED"}:return j
        time.sleep(.1)
    raise AssertionError("actual job did not complete")


def submit(client,base,cfg,rid):
    return client.post("/api/jobs",headers={"Origin":base},json={"request_id":rid,"scenario":cfg})


def test_actual_two_targets_two_modes_and_history_binding(live):
    root,base,client,server=live
    assert client.get("/health").json()=={"status":"ok","mode":MODE}
    assert "STAGE 1" in client.get("/").text
    rows=[]
    for target in ("reservation_v1","order_inventory_v1"):
        for mode in ("normal","faulty"):
            cfg=scenario(target,mode,8,3);rid=f"panel-request-{len(rows):04d}"
            first=submit(client,base,cfg,rid);assert first.status_code==201 and first.json()["request_id"]==rid
            job_id=first.json()["id"];dup=submit(client,base,cfg,rid)
            assert dup.status_code==200 and dup.json()["id"]==job_id
            assert submit(client,base,{**cfg,"quantity":2},rid).status_code==409
            job=wait(client,job_id);normal=mode=="normal"
            assert job["state"]==("SUCCEEDED" if normal else "BLOCKED") and job["qa_status"]==("PASS" if normal else "FAIL")
            assert job["units"]==(3 if normal else 6) and job["expected_outcome_met"] is True
            ev=client.get("/api/jobs/"+job_id+"/evidence").json()
            assert ev["run_id"]==job["run_id"] and ev["registry_scenario_sha256"]==job["scenario_sha256"]==registered_digest(cfg)
            assert len(ev["tasks"])==4 and len(ev["attempts"])==5 and len(ev["effects"])==1
            assert ev["stale_finish_rejected"] and ev["stale_effect_rejected"]
            if not normal:assert job["fingerprint"] and all("retry-idempotency-violation" in x for x in job["fingerprint"])
            rows.append(job)
    assert len({j["run_id"] for j in rows})==len(client.get("/api/jobs").json()["jobs"])==4
    # Identical scenario, explicit new request gives new genuine scope/run.
    same=rows[0];again=submit(client,base,same["scenario"],"panel-request-again")
    assert again.status_code==201;next_job=wait(client,again.json()["id"])
    assert next_job["run_id"]!=same["run_id"] and next_job["scenario_sha256"]==same["scenario_sha256"]
    result_path=root/next_job["id"]/"result.json";saved=result_path.read_bytes()
    db_path=root/next_job["id"]/"workflow.sqlite3";saved_db=db_path.read_bytes()
    def assert_rejected():
        blocked=client.get("/api/jobs/"+next_job["id"]).json()
        assert blocked["state"]=="ERROR" and not blocked["evidence_available"] and "run_id" not in blocked
        assert client.get("/api/jobs/"+next_job["id"]+"/evidence").status_code==404
        assert next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"]==next_job["id"])["state"]=="ERROR"
    try:
        result_path.write_bytes((root/same["id"]/"result.json").read_bytes());assert_rejected()
        # Swapping both mutually consistent previous files still cannot change
        # the independently stored queue binding.
        db_path.write_bytes((root/same["id"]/"workflow.sqlite3").read_bytes());assert_rejected()
    finally:result_path.write_bytes(saved);db_path.write_bytes(saved_db)
    for label in ("attempts","effects","crash","stale"):
        value=json.loads(saved)
        if label in {"attempts","effects"}:value[label]=[]
        elif label=="crash":value["crash"]["pid"]=0
        else:value["stale_finish_rejected"]=False
        try:
            result_path.write_text(json.dumps(value),encoding="utf8");assert_rejected()
        finally:result_path.write_bytes(saved)
    assert client.get("/api/jobs/"+next_job["id"]).json()["run_id"]==next_job["run_id"]
    con=sqlite3.connect(root/"queue.sqlite3")
    try:
        assert con.execute("SELECT b.run_id,b.result_sha256,j.state FROM registered_binding b JOIN job j ON j.id=b.job_id WHERE j.id=?",(next_job["id"],)).fetchone()==(next_job["run_id"],hashlib.sha256(saved).hexdigest(),"SUCCEEDED")
        assert con.execute("SELECT count(DISTINCT run_id) FROM registered_binding").fetchone()[0]==5
    finally:con.close()


def test_registered_http_boundaries_zero_jobs(live):
    root,base,client,server=live;cfg=scenario("order_inventory_v1","normal",8,3)
    payload={"request_id":"panel-security-0001","scenario":cfg}
    for h,code in [({"Origin":"http://evil.invalid"},403),({"Origin":base,"Host":"evil.invalid"},403),
                   ({"Origin":base,"Sec-Fetch-Site":"cross-site"},403),({"Origin":base,"Content-Type":"text/plain"},415)]:
        response=client.post("/api/jobs",headers=h,json=payload);assert response.status_code==code
    for update in [{"target":"unknown"},{"url":"http://127.0.0.1:22"},{"command":"demo"},{"quantity":True},{"quantity":9},{"limit":0},{"schema_version":True}]:
        assert submit(client,base,{**cfg,**update},"panel-security-0001").status_code==400
    raw='{"request_id":"panel-security-0001","request_id":"panel-security-0002","scenario":{}}'
    assert client.post("/api/jobs",headers={"Origin":base,"Content-Type":"application/json"},content=raw).status_code==400
    # Oversize is rejected before reading/allocating the body. Windows may
    # abort the connection when unread excess bytes are discarded; only that
    # fail-closed transport result is allowed here, followed by independent zero jobs.
    with socket.create_connection(("127.0.0.1",server.server_port),timeout=4) as c:
        c.settimeout(4);started=time.monotonic()
        c.sendall((f"POST /api/jobs HTTP/1.1\r\nHost:127.0.0.1:{server.server_port}\r\nOrigin: {base}\r\nContent-Type:application/json\r\nContent-Length:4097\r\n\r\n").encode())
        assert b"400" in c.recv(4096).split(b"\r\n",1)[0] and time.monotonic()-started<1.5
    try:
        assert client.post("/api/jobs",headers={"Origin":base,"Content-Type":"application/json"},content=b"x"*4097).status_code==400
    except httpx.ReadError as e:
        assert "10053" in str(e) or "10054" in str(e)
    deeply_nested=b"["*1200+b"0"+b"]"*1200
    assert client.post("/api/jobs",headers={"Origin":base,"Content-Type":"application/json"},content=deeply_nested).status_code==400
    assert client.get("/api/jobs/not-a-job").status_code==404
    assert client.get("/unknown",headers={"Host":"evil.invalid"}).status_code==403
    for invalid_host in ("localhost:0","localhost:99999","localhost:123456","localhost:abc"):
        assert client.get("/health",headers={"Host":invalid_host}).status_code==403
    assert client.get("/unknown").status_code==404
    assert client.options("/api/jobs").status_code==405
    with socket.create_connection(("127.0.0.1",server.server_port),timeout=4) as c:
        c.settimeout(4);started=time.monotonic()
        c.sendall((f"POST /api/jobs HTTP/1.1\r\nHost:127.0.0.1:{server.server_port}\r\nOrigin: {base}\r\nContent-Type:application/json\r\nContent-Length:500\r\n\r\n{{").encode())
        data=c.recv(4096);assert b"400" in data.split(b"\r\n",1)[0] and 1.5<=time.monotonic()-started<4
    assert client.get("/api/jobs").json()["jobs"]==[]
    assert not any(x.is_dir() for x in root.iterdir())


def test_registered_queue_hash_tamper_before_worker(tmp_path,monkeypatch):
    import agent_reliability_poc.registered_workbench as mod
    root=tmp_path/"queue";q=RegisteredJobQueue(root);q.close();calls=[]
    monkeypatch.setattr(mod,"execute_registered",lambda *a,**k:calls.append(True))
    cfg=scenario("order_inventory_v1","normal",8,3);j="b"*32
    con=sqlite3.connect(root/"queue.sqlite3")
    try:
        con.execute("INSERT INTO job VALUES(?,?,?,?,?,?,?,NULL)",(j,"panel-tamper-0001",canonical({**cfg,"quantity":1}),registered_digest(cfg),"QUEUED",time.time(),time.time()));con.commit()
    finally:con.close()
    q=RegisteredJobQueue(root)
    try:
        until=time.monotonic()+5
        while time.monotonic()<until:
            value=q.get(j)
            if value["state"]=="ERROR":break
            time.sleep(.05)
        assert value["state"]=="ERROR" and value["evidence_available"] is False and calls==[] and not (root/j).exists()
    finally:q.close()


def test_queue_namespace_rejects_mixing_legacy_and_registered(tmp_path):
    old=tmp_path/"old";q=JobQueue(old);q.close();saved=(old/"queue.sqlite3").read_bytes()
    with pytest.raises(RuntimeError):RegisteredJobQueue(old)
    assert (old/"queue.sqlite3").read_bytes()==saved
    new=tmp_path/"new";q=RegisteredJobQueue(new);q.close();saved=(new/"queue.sqlite3").read_bytes()
    with pytest.raises(RuntimeError):JobQueue(new)
    assert (new/"queue.sqlite3").read_bytes()==saved
    # Registered restart uses its own persisted namespace normally.
    q=RegisteredJobQueue(new);q.close()


def test_registered_path_rejects_escape_symlink(tmp_path):
    root=tmp_path/"q";outside=tmp_path/"outside";outside.mkdir()
    q=RegisteredJobQueue(root)
    try:
        with pytest.raises(ValueError):q._paths("../escape")
        folder=root/("a"*32)
        try:
            folder.symlink_to(outside,target_is_directory=True)
        except OSError:
            # The Windows host may disallow symlink creation. The invalid path
            # guard above remains an actual test; report the explicit limit.
            return
        with pytest.raises(ValueError):q._paths("a"*32)
        assert not (outside/"result.json").exists()
    finally:q.close()
