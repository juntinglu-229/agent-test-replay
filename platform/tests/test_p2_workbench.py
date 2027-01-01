import concurrent.futures,http.client,json,threading,time,sqlite3
from pathlib import Path
import pytest
from agent_reliability_poc.p2_workbench import create_server,JobQueue

@pytest.fixture
def service(tmp_path):
    server=create_server(tmp_path/"queue",0);t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
    try:yield server
    finally:server.shutdown();server.server_close();server.jobs.close();t.join()

def req(server,method,path,body=None,headers=None):
    h=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=8);hd={"Host":f"127.0.0.1:{server.server_port}"}
    if method=="POST":hd.update({"Content-Type":"application/json","Origin":f"http://127.0.0.1:{server.server_port}"})
    if headers:hd.update(headers)
    raw=json.dumps(body).encode() if body is not None else None
    h.request(method,path,body=raw,headers=hd);r=h.getresponse();data=r.read();status=r.status;ctype=r.getheader("Content-Type");h.close();return status,json.loads(data) if "json" in ctype else data.decode()

def wait(server,i):
    seen=set();deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        status,j=req(server,"GET","/api/jobs/"+i);assert status==200;seen.add(j["state"])
        if j["state"] in {"SUCCEEDED","BLOCKED","ERROR","INTERRUPTED"}:return j,seen
        time.sleep(.1)
    raise AssertionError("job timed out")

def test_real_workflow_normal_faulty_and_distinct_new_run(service):
    s=service;assert req(s,"GET","/")[0]==200
    n=req(s,"POST","/api/jobs",{"mode":"normal","request_id":"normal-request-001"});assert n[0]==201
    repeated=req(s,"POST","/api/jobs",{"mode":"normal","request_id":"normal-request-001"});assert repeated[0]==200 and repeated[1]["id"]==n[1]["id"]
    f=req(s,"POST","/api/jobs",{"mode":"faulty","request_id":"faulty-request-001"});assert f[0]==201 and f[1]["id"]!=n[1]["id"]
    normal,seen=wait(s,n[1]["id"]);assert normal["state"]=="SUCCEEDED" and normal["booked"]==1 and normal["combined_qa"]=="PASS" and len(normal["tasks"])==4
    faulty,_=wait(s,f[1]["id"]);assert faulty["state"]=="BLOCKED" and faulty["booked"]==2 and faulty["combined_qa"]=="FAIL"
    for job in (normal,faulty):
        code,e=req(s,"GET","/api/jobs/"+job["id"]+"/evidence");assert code==200 and e["run_id"]==job["run_id"] and len(e["effects"])==1 and len(e["crashes"])==1 and e["crashes"][0]["return_code"]!=0
        assert e["qa"]["checks"]["actual_run_evidence"]["run_id"]==job["run_id"]
    new=req(s,"POST","/api/jobs",{"mode":"normal","request_id":"normal-request-002"});assert new[0]==201
    again,_=wait(s,new[1]["id"]);assert again["state"]=="SUCCEEDED" and again["run_id"] not in {normal["run_id"],faulty["run_id"]}
    assert len(req(s,"GET","/api/jobs")[1]["jobs"])==3

def test_concurrent_duplicate_submit_one_job(service):
    s=service;body={"mode":"normal","request_id":"concurrent-request-1"}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda _:req(s,"POST","/api/jobs",body),range(12)))
    assert sum(x[0]==201 for x in results)==1 and len({x[1]["id"] for x in results})==1
    i=results[0][1]["id"];assert wait(s,i)[0]["booked"]==1
    assert len(req(s,"GET","/api/jobs")[1]["jobs"])==1

def test_http_host_origin_content_and_request_boundary(service):
    s=service;b={"mode":"normal","request_id":"boundary-request-1"};
    assert req(s,"GET","/health",headers={"Host":"example.invalid"})[0]==403
    assert req(s,"POST","/api/jobs",b,{"Origin":"https://example.invalid"})[0]==403
    for _ in range(10):
        assert req(s,"POST","/api/jobs",b,{"Sec-Fetch-Site":"cross-site"})[0]==403
    assert req(s,"POST","/api/jobs",b,{"Content-Type":"text/plain"})[0]==415
    assert req(s,"POST","/api/jobs",{**b,"url":"https://example.invalid"})[0]==400
    assert req(s,"POST","/api/jobs",{**b,"mode":"real"})[0]==400
    assert req(s,"GET","/api/jobs/../queue.sqlite3")[0]==404
    assert req(s,"GET","/api/jobs")[1]["jobs"]==[]
    a=req(s,"POST","/api/jobs",b);assert a[0]==201;assert req(s,"POST","/api/jobs",{**b,"mode":"faulty"})[0]==409
    assert wait(s,a[1]["id"])[0]["state"]=="SUCCEEDED"

def test_restart_marks_active_interrupted_without_redo(tmp_path):
    p=tmp_path/"q";q=JobQueue(p);q.close();i="a"*32
    with sqlite3.connect(p/"queue.sqlite3") as d:d.execute("INSERT INTO job VALUES(?,?,?,?,?,?,NULL)",(i,"restarted-request-1","normal","RUNNING",time.time(),time.time()))
    q=JobQueue(p)
    try:
        job=q.get(i);assert job["state"]=="INTERRUPTED" and job["error_code"]=="server_interrupted" and not (p/i).exists()
        existing,created=q.create("normal","restarted-request-1");assert not created and existing["id"]==i
        with pytest.raises(RuntimeError):JobQueue(p)
    finally:q.close()


def test_real_http_error_state_and_new_independent_execution(service,monkeypatch):
    import agent_reliability_poc.p2_workbench as mod
    real=mod._verify_replay_source;monkeypatch.setattr(mod,"_verify_replay_source",lambda *a:False)
    a=req(service,"POST","/api/jobs",{"mode":"normal","request_id":"error-test-request-1"});assert a[0]==201
    job,_=wait(service,a[1]["id"]);assert job["state"]=="ERROR" and job["error_code"]=="execution_failed" and not job["evidence_available"]
    repeated=req(service,"POST","/api/jobs",{"mode":"normal","request_id":"error-test-request-1"});assert repeated[0]==200 and repeated[1]["id"]==job["id"]
    monkeypatch.setattr(mod,"_verify_replay_source",real)
    b=req(service,"POST","/api/jobs",{"mode":"normal","request_id":"error-test-request-2"});assert b[0]==201 and b[1]["id"]!=job["id"]
    assert wait(service,b[1]["id"])[0]["state"]=="SUCCEEDED"


def test_malicious_content_lengths_and_read_timeout_no_job(service):
    import socket
    port=service.server_port
    def raw(headers,body=b""):
        with socket.create_connection(("127.0.0.1",port),timeout=5) as c:
            c.settimeout(5);start=time.monotonic();c.sendall((f"POST /api/jobs HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n"+headers+"\r\n\r\n").encode()+body)
            data=b""
            while b"\r\n" not in data:data+=c.recv(512)
            return int(data.split(b" ")[1]),time.monotonic()-start
    origin=f"Origin: http://127.0.0.1:{port}\r\n"
    status,elapsed=raw(origin+"Content-Length: 999999999");assert status==400 and elapsed<2
    assert raw(origin+"Content-Length: -1")[0]==400
    assert raw(origin+"Content-Length: 1\r\nContent-Length: 1")[0]==400
    assert raw(origin+"Transfer-Encoding: chunked\r\nContent-Length: 1")[0]==415
    status,elapsed=raw("Origin: https://example.invalid\r\nContent-Length: 512",b"{");assert status==403 and 1.5<=elapsed<4.5
    status,elapsed=raw(origin+"Content-Length: 512",b"{");assert status==400 and 1.5<=elapsed<4.5
    assert req(service,"GET","/api/jobs")[1]["jobs"]==[]


def test_poll_readonly_connection_explicitly_closed(service,monkeypatch):
    import agent_reliability_poc.p2_workbench as mod
    a=req(service,"POST","/api/jobs",{"mode":"normal","request_id":"closure-test-request"});assert a[0]==201
    i=a[1]["id"];assert wait(service,i)[0]["state"]=="SUCCEEDED"
    real=sqlite3.connect;opened=[];closed=[]
    class Tracked(sqlite3.Connection):
        def close(self):closed.append(id(self));return super().close()
    def connect(*args,**kw):
        if args and isinstance(args[0],str) and "mode=ro" in args[0]:
            c=real(*args,**kw,factory=Tracked);opened.append(id(c));return c
        return real(*args,**kw)
    monkeypatch.setattr(mod.sqlite3,"connect",connect)
    for _ in range(10):assert req(service,"GET","/api/jobs/"+i)[1]["state"]=="SUCCEEDED"
    assert len(opened)==len(closed)==10 and opened==closed
