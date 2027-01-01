import json
import threading
from http.server import ThreadingHTTPServer
from urllib.request import ProxyHandler, Request, build_opener

from agent_test_replay.workbench import RunStore, make_handler

LOCAL = build_opener(ProxyHandler({}))


def test_workbench_run_history_replay_shrink_and_restart(tmp_path):
    db_path = tmp_path / "runs.db"
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(RunStore(db_path)))
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        sample = json.loads(LOCAL.open(base + "/api/sample/late_payment_noisy_fault.json").read())
        req = Request(base + "/api/run", data=json.dumps({"scenario": sample}).encode(),
                      headers={"Content-Type":"application/json"}, method="POST")
        run = json.loads(LOCAL.open(req).read())
        assert run["status"] == "VIOLATION"
        replay_req = Request(base + f"/api/runs/{run['run_id']}/replay", data=b"{}", method="POST")
        replayed = json.loads(LOCAL.open(replay_req).read())
        assert replayed["replay_matches"]
        assert replayed["run_id"] != run["run_id"]
        shrink_req = Request(base + f"/api/runs/{run['run_id']}/shrink", data=b"{}", method="POST")
        shrunk = json.loads(LOCAL.open(shrink_req).read())
        assert shrunk["reduced_length"] < shrunk["original_length"]
        server.shutdown(); thread.join(); server.server_close()
        server2 = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(RunStore(db_path)))
        thread2 = threading.Thread(target=server2.serve_forever, daemon=True); thread2.start()
        try:
            history = json.loads(LOCAL.open(f"http://127.0.0.1:{server2.server_port}/api/history").read())
            assert len(history) == 3
        finally:
            server2.shutdown(); thread2.join(); server2.server_close()
    finally:
        if thread.is_alive(): server.shutdown(); thread.join(); server.server_close()


