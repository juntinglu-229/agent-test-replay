import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from agent_reliability_poc.store import Store

ROOT = Path(__file__).resolve().parents[1]


def _json_get(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=1) as response:
        return response.status, response.read()


def _start_api(db, port):
    process = subprocess.Popen([sys.executable, "-m", "agent_reliability_poc.cli", "api",
                                "--db", str(db), "--port", str(port)], cwd=ROOT,
                               env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        if process.poll() is not None:
            raise AssertionError("API process exited before health check")
        try:
            status, body = _json_get(f"http://127.0.0.1:{port}/v1/health")
            if status == 200:
                return process
        except Exception:
            time.sleep(0.05)
    process.terminate();process.wait(timeout=5)
    raise AssertionError("API process did not become healthy")


def test_sqlite_run_survives_two_real_api_processes(tmp_path):
    db = tmp_path / "restart.sqlite3"
    with Store(db) as store:
        run_id = store.create_run("restart", "1", [
            {"task_key": "policy", "kind": "policy_check", "depends_on": [], "input": {}}
        ])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0));port = sock.getsockname()[1]
    first = _start_api(db, port)
    try:
        status, body = _json_get(f"http://127.0.0.1:{port}/v1/runs/{run_id}")
        assert status == 200 and run_id.encode() in body
    finally:
        first.terminate();first.wait(timeout=5)
    second = _start_api(db, port)
    try:
        status, body = _json_get(f"http://127.0.0.1:{port}/v1/runs/{run_id}")
        assert status == 200 and run_id.encode() in body
        assert b'"status":"PENDING"' in body
    finally:
        second.terminate();second.wait(timeout=5)
