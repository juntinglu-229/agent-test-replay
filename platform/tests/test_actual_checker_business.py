import json,threading
from copy import deepcopy
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import pytest
from agent_reliability_poc.actual_run_checker import check_actual_run
from agent_reliability_poc.store import Store
from test_qa_gate_valid_fixture import valid_gate_fixture

@pytest.fixture
def checker_fixture(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.requests.append((self.path,self.headers.get("X-ATR-Run-Scope"),self.headers.get("X-Agent-Tool-Call-ID")))
            item="inventory" if "/inventory/" in self.path else "reservation"
            body=json.dumps(self.server.responses[item]).encode();self.send_response(self.server.status);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*a):pass
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler);server.requests=[];server.status=200
    base=f"http://127.0.0.1:{server.server_port}"
    with Store(tmp_path/"actual.sqlite3") as store:
        run_id,qa=valid_gate_fixture(store,base);run=store.get_run(run_id)
    obs=qa["checks"]["actual_run_evidence"]["observed"];server.responses={k:deepcopy(obs[k]) for k in ("inventory","reservation")}
    t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
    try: yield run,base+"/normal",server
    finally:server.shutdown();server.server_close();t.join()


def _set_durable_after(run, body):
    task=next(t for t in run["tasks"] if t["task_key"]=="inventory_after");task["result"]["body"]=deepcopy(body)
    next(a for a in run["attempts"] if a["task_id"]==task["task_id"])["result"]["body"]=deepcopy(body)


def test_valid_actual_run_live_pass(checker_fixture):
    run,base,server=checker_fixture;result=check_actual_run(run,base)
    assert result["qa_status"]=="PASS" and all(result["checks"].values())
    assert len(server.requests)==2 and all(x[1]=="gate-valid-scope" for x in server.requests)
    assert server.requests[0][2]!=server.requests[1][2]


@pytest.mark.parametrize("variant",["held_zero","capacity_inflated","wrong_inventory_sku","wrong_reservation_sku","negative_reserved","bool_quantity","wrong_quantity","scope","durable_live_mismatch","duplicate_with_inflated_capacity","false_fence","bad_policy","wrong_target","http_error","missing_reservation","held_zero_both"])
def test_bad_actual_run_never_passes(checker_fixture,variant):
    run,base,server=checker_fixture
    assert check_actual_run(run,base)["qa_status"]=="PASS"
    inv=server.responses["inventory"];res=server.responses["reservation"]
    if variant=="held_zero":inv.update(reserved=0,available=1)
    elif variant=="capacity_inflated":inv.update(capacity=2,available=1)
    elif variant=="wrong_inventory_sku":inv["sku"]="wrong"
    elif variant=="wrong_reservation_sku":res["sku"]="wrong"
    elif variant=="negative_reserved":inv.update(reserved=-1,available=2)
    elif variant=="bool_quantity":res["quantity"]=True
    elif variant=="wrong_quantity":res["quantity"]=2
    elif variant=="scope": next(t for t in run["tasks"] if t["task_key"]=="inventory_after")["input"]["scope"]="other"
    elif variant=="durable_live_mismatch": _set_durable_after(run,{**inv,"reserved":0,"available":1})
    elif variant=="duplicate_with_inflated_capacity":inv.update(capacity=2,reserved=2,available=0);_set_durable_after(run,inv)
    elif variant=="false_fence":next(a for a in run["attempts"] if a["worker_id"]=="worker-a")["fence"]=True
    elif variant=="bad_policy":next(t for t in run["tasks"] if t["task_key"]=="policy")["input"]["capacity"]=True
    elif variant=="wrong_target":base=base.replace("/normal","/faulty")
    elif variant=="http_error":server.status=503
    elif variant=="missing_reservation":del res["quantity"]
    elif variant=="held_zero_both":inv.update(reserved=0,available=1);_set_durable_after(run,inv)
    else:raise AssertionError("missing mutation")
    actual=check_actual_run(run,base);assert actual["qa_status"]==("ERROR" if variant=="http_error" else "UNKNOWN")


def test_coherent_capacity_violation_has_actual_fingerprint(checker_fixture):
    run,base,server=checker_fixture;assert check_actual_run(run,base)["qa_status"]=="PASS"
    inv=server.responses["inventory"];inv.update(reserved=2,available=-1);_set_durable_after(run,inv)
    result=check_actual_run(run,base)
    assert result["qa_status"]=="FAIL" and result["fingerprint"]==["actual-run:capacity-exceeded|inventory-after","actual-run:reservation-quantity-exceeded|inventory-after"]
