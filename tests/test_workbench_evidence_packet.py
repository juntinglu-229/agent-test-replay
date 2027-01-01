import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from urllib.parse import urlencode
import pytest
from agent_test_replay.workbench import RunStore, make_handler

def test_actual_evidence_export(tmp_path):
    server=ThreadingHTTPServer(("127.0.0.1",0),make_handler(RunStore(tmp_path/"runs.db")))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f"http://127.0.0.1:{server.server_port}"
    local=build_opener(ProxyHandler({}))
    def get(path):
        return json.loads(local.open(base+path).read())
    def post(path, obj):
        req=Request(base+path,data=json.dumps(obj).encode(),headers={"Content-Type":"application/json"},method="POST")
        return json.loads(local.open(req).read())
    try:
        scenario=get("/api/sample/late_payment_noisy_fault.json")
        a=post("/api/run",{"scenario":scenario})
        b=post(f"/api/runs/{a['run_id']}/replay",{})
        s=post(f"/api/runs/{a['run_id']}/shrink",{})
        params=urlencode({"original_id":a["run_id"],"replay_id":b["run_id"],"shrink_id":s["run_id"]})
        packet=get("/api/evidence?"+params)
        assert packet["schema_version"]=="1.0"
        assert packet["original"]["status"]=="VIOLATION"
        assert packet["original"]["step_count"]==len(a["steps"])
        assert packet["replay"]["state"]=="match"
        assert packet["shrink"]["state"]=="preserved"
        assert packet["shrink"]["actually_shortened"]
        assert "server parent lineage is not recorded" in packet["provenance"]
        assert "scenario" not in packet and "steps" not in packet["original"]
        only=get("/api/evidence?"+urlencode({"original_id":a["run_id"]}))
        assert only["replay"]["state"]=="unknown" and only["shrink"]["state"]=="unknown"
        same=get("/api/evidence?"+urlencode({"original_id":a["run_id"],"replay_id":a["run_id"]}))
        assert same["replay"]["state"]=="invalid"
        for query in ("", "?original_id=", "?original_id=missing", "?original_id=x&original_id=y", "?original_id=x&weird=y"):
            with pytest.raises(HTTPError) as caught: local.open(base+"/api/evidence"+query)
            assert caught.value.code==400
    finally:
        server.shutdown();thread.join(timeout=5);server.server_close()
