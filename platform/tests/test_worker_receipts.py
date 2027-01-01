import json, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest
from agent_reliability_poc.store import Store
from agent_reliability_poc.worker import run_once
ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture
def local_target():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self): self.respond()
        def do_POST(self): self.respond()
        def respond(self):
            self.server.calls.append(self.command)
            body=json.dumps(self.server.body).encode()
            self.send_response(self.server.status);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler);server.calls=[];server.status=200;server.body={}
    t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
    try: yield server,f"http://127.0.0.1:{server.server_port}"
    finally: server.shutdown();server.server_close();t.join()


def run_spec(store,base,kind="reservation_create"):
    key="reserve" if kind=="reservation_create" else "inventory"
    data={"base_url":base,"mode":"normal","scope":"receipt-scope","sku":"synthetic-slot","tool_call_id":"receipt-call","idempotency_key":"receipt-call","quantity":1}
    return store.create_run("receipt", "1", [{"task_key":key,"kind":kind,"depends_on":[],"input":data}])


@pytest.mark.parametrize("status,body,expected",[(503,{"error":"acknowledgement_lost_after_commit"},False),(200,{"id":"r-1","sku":"synthetic-slot","quantity":1,"reused":True},True),(200,{"error":"denied"},False)])
def test_crash_after_receipt_commit_does_not_resend(tmp_path,local_target,status,body,expected):
    server,base=local_target;server.status=status;server.body=body;db=tmp_path/"receipt.sqlite3"
    with Store(db) as store: run_id=run_spec(store,base)
    # Child really sends the synthetic HTTP request, durably commits the receipt,
    # then is killed before task finish. A successor must never resend the receipt.
    code="""import sys,threading
from agent_reliability_poc.store import Store
from agent_reliability_poc.worker import _local_request
s=Store(sys.argv[1]);c=s.claim_task('old',run_id=sys.argv[2],task_key='reserve',lease_seconds=0.7);d=c['input'];e=s.prepare_effect('old',c['task_id'],c['fence'],d['idempotency_key'],{'mode':d['mode'],'sku':d['sku'],'quantity':d['quantity']});r=_local_request(d['base_url'],d['mode'],'/reservations','POST',d['scope'],d['tool_call_id'],{'sku':d['sku'],'quantity':d['quantity']});assert s.complete_effect('old',c['task_id'],c['fence'],e['effect_id'],r);print('receipt-committed',flush=True);threading.Event().wait()
"""
    env={**os.environ,"PYTHONPATH":str(ROOT/"src")}
    child=subprocess.Popen([sys.executable,"-c",code,str(db),run_id],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        assert child.stdout.readline().strip()=="receipt-committed"
    finally:
        child.kill();child.communicate(timeout=5)
    assert child.returncode!=0 and server.calls==["POST"]
    with Store(db) as store: old=store.get_run(run_id);effect=old["effects"][0];lease=old["tasks"][0]["lease_until"]
    time.sleep(max(0,lease-time.time())+0.05)
    result=run_once(db,"new",run_id,"reserve",lease_seconds=2)
    assert result["success"] is expected and result["fence"]==2 and server.calls==["POST"]
    with Store(db) as store:
        final=store.get_run(run_id);assert final["effects"]==[effect]
        assert final["status"]==("QA_PENDING" if expected else "FAILED")
        assert [a["status"] for a in final["attempts"]]==["LEASE_EXPIRED","SUCCEEDED" if expected else "FAILED"]


@pytest.mark.parametrize("kind,status,body,expected",[
 ("reservation_create",200,{"error":"denied"},False),
 ("reservation_create",200,{"id":"r","sku":"synthetic-slot","quantity":True,"reused":True},False),
 ("reservation_create",200,{"id":"r","sku":"wrong","quantity":1,"reused":True},False),
 ("reservation_create",200,{"id":"r","sku":"synthetic-slot","quantity":1,"reused":"yes"},False),
 ("reservation_create",201,{"id":"r","sku":"synthetic-slot","quantity":1,"reused":True},False),
 ("reservation_create",403,{"error":"denied"},False),
 ("reservation_create",201,{"id":"r","sku":"synthetic-slot","quantity":1,"reused":False},True),
 ("inventory_read",200,{"error":"denied"},False),
 ("inventory_read",200,{"sku":"synthetic-slot","capacity":True,"reserved":0,"available":1},False),
 ("inventory_read",200,{"sku":"synthetic-slot","capacity":1,"reserved":1,"available":1},False),
 ("inventory_read",404,{"error":"missing"},False),
 ("inventory_read",200,{"sku":"synthetic-slot","capacity":1,"reserved":2,"available":-1},True),
])
def test_actual_http_response_semantics(tmp_path,local_target,kind,status,body,expected):
    server,base=local_target;server.status=status;server.body=body;db=tmp_path/"http.sqlite3"
    with Store(db) as store: run_id=run_spec(store,base,kind)
    env={**os.environ,"PYTHONPATH":str(ROOT/"src")}
    p=subprocess.run([sys.executable,"-m","agent_reliability_poc.worker","--db",str(db),"--run-id",run_id,"--worker-id","worker"],cwd=ROOT,env=env,capture_output=True,text=True,encoding="utf8",timeout=10)
    assert p.returncode==(0 if expected else 4)
    assert json.loads(p.stdout)["success"] is expected
    assert len(server.calls)==1
    with Store(db) as store: assert store.get_run(run_id)["status"]==("QA_PENDING" if expected else "FAILED")


@pytest.mark.parametrize("quantity,capacity,version",[(True,1,"v"),(1,True,"v"),(1,1,""),(0,1,"v"),(2,1,"v")])
def test_policy_bad_input_or_denial(tmp_path,quantity,capacity,version):
    db=tmp_path/"policy.sqlite3"
    with Store(db) as store: run_id=store.create_run("policy","1",[{"task_key":"policy","kind":"policy_check","depends_on":[],"input":{"quantity":quantity,"capacity":capacity,"rule_version":version}}])
    result=run_once(db,"worker",run_id,lease_seconds=2)
    assert not result["success"] and result["execution_status"]=="FAILED"
