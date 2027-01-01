"""Actual two-target downloads and independent offline verification controls."""
from __future__ import annotations
import copy
import hashlib
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
import httpx
import pytest
from agent_reliability_poc.registered_workbench import create_registered_server
from agent_reliability_poc.p3_workbench import create_server
from agent_reliability_poc.registered_targets import scenario

VERIFIER=Path(__file__).resolve().parents[1]/"scripts"/"verify_registered_export.py"


def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf8")


def encoded(bundle):return canonical(bundle)+b"\n"


def anchors(job):
    e=job["export"]
    return {"job":job["id"],"request-sha256":hashlib.sha256(job["request_id"].encode("ascii")).hexdigest(),"run":job["run_id"],"config-sha256":job["scenario_sha256"],
            "result-sha256":e["source_result_sha256"],"payload-sha256":e["payload_sha256"]}


def verify_file(path,expected):
    args=[sys.executable,str(VERIFIER),str(path)]
    for k,v in expected.items():args.extend(("--expected-"+k,v))
    result=subprocess.run(args,capture_output=True,text=True,timeout=10,encoding="utf8")
    return result.returncode,json.loads(result.stdout)


@pytest.fixture(scope="module")
def actual_exports(tmp_path_factory):
    root=tmp_path_factory.mktemp("actual-export");data=root/"queue"
    s=create_registered_server(data,0);thread=threading.Thread(target=s.serve_forever,daemon=True);thread.start();base=f"http://127.0.0.1:{s.server_port}"
    rows=[]
    try:
        with httpx.Client(base_url=base,trust_env=False,timeout=5) as c:
            cases=[("reservation_v1","normal"),("reservation_v1","faulty"),("order_inventory_v1","normal"),("order_inventory_v1","faulty"),("reservation_v1","normal")]
            for i,(target,mode) in enumerate(cases):
                cfg=scenario(target,mode,8,3);cfg["name"]="PRIVATE-DISPLAY-NAME" # benign synthetic marker, never exported
                response=c.post("/api/jobs",headers={"Origin":base},json={"request_id":f"SYNTHETIC-PRIVATE-TOKEN-{i:010d}","scenario":cfg})
                assert response.status_code==201;job_id=response.json()["id"]
                # A newly queued/running job cannot export.
                assert c.get("/api/jobs/"+job_id+"/export").status_code==404
                until=time.monotonic()+30
                while time.monotonic()<until:
                    j=c.get("/api/jobs/"+job_id).json()
                    if j["state"] in {"SUCCEEDED","BLOCKED","ERROR","INTERRUPTED"}:break
                    time.sleep(.1)
                normal=mode=="normal";assert j["state"]==("SUCCEEDED" if normal else "BLOCKED")
                assert j["qa_status"]==("PASS" if normal else "FAIL") and "export" in j
                dl=c.get("/api/jobs/"+job_id+"/export")
                assert dl.status_code==200 and dl.headers["Content-Disposition"]==f'attachment; filename="registered-evidence-{job_id}.json"'
                raw=dl.content;assert len(raw)<=32768 and b"PRIVATE-DISPLAY-NAME" not in raw and b"SYNTHETIC-PRIVATE-TOKEN" not in raw and j["request_id"].encode("ascii") not in raw
                for marker in (b'"request_id"',b'"stdout"',b'"stderr"',b'"base_url"',b'"scenario_name"',b'"worker_id"',b'"pid"',b'"tool_call_id"',b'"scope":"private',b'http://'):
                    assert marker not in raw
                path=root/f"export-{i}.json";path.write_bytes(raw)
                code,verification=verify_file(path,anchors(j));assert code==0 and verification["verified"] and verification["run_id"]==j["run_id"]
                rows.append((j,path,raw))
            assert len({j["run_id"] for j,_,_ in rows})==5
            yield root,data,base,c,rows
    finally:s.shutdown();s.server_close();s.jobs.close();thread.join(5)


def test_actual_normal_fault_both_targets_verified(actual_exports):
    _,_,_,_,rows=actual_exports
    assert [(json.loads(raw)["payload"]["config"]["target"],j["qa_status"]) for j,_,raw in rows[:4]]==[("reservation_v1","PASS"),("reservation_v1","FAIL"),("order_inventory_v1","PASS"),("order_inventory_v1","FAIL")]
    order=json.loads(rows[3][2])["payload"]["qa"]["business"]
    assert order["stock"]["remaining_stock"]==2 and order["stock"]["ledger_credit"]==42 and len(order["orders"])==2


@pytest.mark.parametrize("mutation",["whitespace","payload_unhashed","payload_rehashed","extra_field","bool_qty","wrong_fingerprint","wrong_business","old_bundle"])
def test_offline_rejects_tamper_rehashed_schema_or_old_bundle(actual_exports,tmp_path,mutation):
    _,_,_,_,rows=actual_exports
    job,_,raw=rows[3];expected=anchors(job);b=json.loads(raw)
    if mutation=="whitespace":bad=raw+b" "
    elif mutation=="old_bundle":bad=rows[0][2]
    else:
        if mutation=="payload_unhashed":b["payload"]["units_observed"]=5
        elif mutation=="payload_rehashed":b["payload"]["units_observed"]=5
        elif mutation=="extra_field":b["payload"]["private_path"]="not allowed"
        elif mutation=="bool_qty":b["payload"]["config"]["quantity"]=True
        elif mutation=="wrong_fingerprint":b["payload"]["qa"]["fingerprint"]=[]
        elif mutation=="wrong_business":b["payload"]["qa"]["business"]["stock"]["ledger_credit"]=7
        if mutation!="payload_unhashed":
            b["payload_sha256"]=hashlib.sha256(canonical(b["payload"])).hexdigest()
            if mutation in {"extra_field","bool_qty","wrong_fingerprint","wrong_business"}:
                # Even if an independently supplied payload anchor is changed,
                # strict schema/semantic recomputation still rejects invalid content.
                expected["payload-sha256"]=b["payload_sha256"]
                if mutation=="bool_qty":b["payload"]["config_projection_sha256"]=hashlib.sha256(canonical(b["payload"]["config"])).hexdigest();b["payload_sha256"]=hashlib.sha256(canonical(b["payload"])).hexdigest();expected["payload-sha256"]=b["payload_sha256"]
        bad=encoded(b)
    path=tmp_path/"bad.json";path.write_bytes(bad)
    code,result=verify_file(path,expected);assert code!=0 and not result["verified"]


def test_same_config_old_whole_export_and_result_db_swap_rejected(actual_exports,tmp_path):
    root,data,base,c,rows=actual_exports
    old,_,raw_old=rows[0];new,_,raw_new=rows[-1]
    assert old["scenario_sha256"]==new["scenario_sha256"] and old["run_id"]!=new["run_id"]
    oldfile=tmp_path/"old.json";oldfile.write_bytes(raw_old)
    assert verify_file(oldfile,anchors(new))[0]!=0
    target=data/new["id"];source=data/old["id"];result=target/"result.json";db=target/"workflow.sqlite3";saved_result=result.read_bytes();saved_db=db.read_bytes()
    try:
        result.write_bytes((source/"result.json").read_bytes());db.write_bytes((source/"workflow.sqlite3").read_bytes())
        assert c.get("/api/jobs/"+new["id"]+"/export").status_code==404
        assert "export" not in c.get("/api/jobs/"+new["id"]).json()
    finally:result.write_bytes(saved_result);db.write_bytes(saved_db)
    assert c.get("/api/jobs/"+new["id"]+"/export").content==raw_new


def test_export_http_boundaries(actual_exports):
    _,_,base,c,rows=actual_exports;job=rows[0][0];route="/api/jobs/"+job["id"]+"/export"
    assert c.get(route,headers={"Host":"evil.invalid"}).status_code==403
    assert c.get(route,headers={"Origin":"http://evil.invalid"}).status_code==403
    assert c.get(route,headers={"Sec-Fetch-Site":"cross-site"}).status_code==403
    for path in (route+"?path=foo",route+"/x","/api/jobs/not-a-job/export","/api/jobs/../export","/api/jobs/"+("0"*32)+"/export","/api/jobs/%2f/export"):
        assert c.get(path).status_code==404
    assert c.get(route,headers={"Origin":base}).status_code==200


def test_legacy_p4_has_no_export_route(tmp_path):
    s=create_server(tmp_path/"p4",0);t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{s.server_port}",trust_env=False,timeout=3) as c:
            assert c.get("/api/jobs/"+("0"*32)+"/export").status_code==404
    finally:s.shutdown();s.server_close();s.jobs.close();t.join(5)


def test_registered_windows_exclusive_bind_rejects_second_listener(tmp_path):
    import os,socket
    if os.name!="nt":pytest.skip("Windows exclusive bind acceptance")
    first=create_registered_server(tmp_path/"first",0);t=threading.Thread(target=first.serve_forever,daemon=True);t.start()
    try:
        port=first.server_port
        with pytest.raises(OSError):create_registered_server(tmp_path/"second",port)
        # Even a second listener explicitly requesting SO_REUSEADDR cannot
        # share the registered Windows exclusive port.
        with socket.socket() as intruder:
            intruder.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            with pytest.raises(OSError):intruder.bind(("127.0.0.1",port))
        with httpx.Client(base_url=f"http://127.0.0.1:{port}",trust_env=False,timeout=3) as c:
            assert c.get("/health").status_code==200
        # An unrelated live listener cannot be displaced by the registered server.
        with socket.socket() as held:
            held.bind(("127.0.0.1",0));held.listen(1);occupied=held.getsockname()[1]
            with pytest.raises(OSError):create_registered_server(tmp_path/"occupied",occupied)
            assert held.getsockname()[1]==occupied
    finally:first.shutdown();first.server_close();first.jobs.close();t.join(5)
