import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
import pytest
from agent_test_replay.workbench import RunStore, make_handler

def test_actual_batch_evidence(tmp_path):
    server=ThreadingHTTPServer(("127.0.0.1",0),make_handler(RunStore(tmp_path/"runs.db")))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f"http://127.0.0.1:{server.server_port}"
    local=build_opener(ProxyHandler({}))
    def get(path):
        return json.loads(local.open(base+path).read())
    def post(path,obj):
        return json.loads(local.open(Request(base+path,data=json.dumps(obj).encode(),headers={"Content-Type":"application/json"},method="POST")).read())
    try:
        scenario=get("/api/sample/late_payment_noisy_fault.json")
        a=post("/api/run",{"scenario":scenario})
        r=post(f"/api/runs/{a['run_id']}/replay",{})
        s=post(f"/api/runs/{a['run_id']}/shrink",{})
        base_case={"original_id":a["run_id"],"replay_id":r["run_id"],"shrink_id":s["run_id"]}
        result=post("/api/evidence/batch",{"cases":[
           {"case_id":"a",**base_case},
           {"case_id":"b","original_id":a["run_id"]},
           {"case_id":"c","original_id":a["run_id"],"replay_id":a["run_id"]},
           {"case_id":"dup",**base_case},{"case_id":"dup",**base_case},
           {"case_id":"missing","original_id":"missing"}
        ]})
        assert result["coverage"]=={"total_rows":6,"valid_cases":3,"excluded_rows":3,"replay_comparable":1,"replay_coverage":1/3}
        assert result["counts"]["replay"]=={"match":1,"mismatch":0,"invalid":1,"unknown":1}
        assert result["counts"]["shrink"]["preserved"]==1
        assert result["counts"]["actually_shortened"]==1
        assert result["match_rate"]==1.0
        assert result["exclusions"]["duplicate_case_ids"]==["dup"]
        assert result["exclusions"]["invalid_packets"]==1
        assert result["cases"][0]["original_id"]==a["run_id"]
        assert result["cases"][0]["replay_id"]==r["run_id"]
        assert result["cases"][0]["shrink_id"]==s["run_id"]
        assert "source" not in result and "steps" not in result["cases"][0] and "fingerprint" not in result["cases"][0]
        assert "parent lineage is not recorded" in result["provenance"]
        assert post("/api/evidence/batch",{"cases":[]})["match_rate"] is None
        for body in ({"cases":{}},{"cases":[{}]*51},{"cases":[],"extra":1}):
            with pytest.raises(HTTPError) as e: post("/api/evidence/batch",body)
            assert e.value.code==400
    finally:
        server.shutdown();thread.join(timeout=5);server.server_close()
