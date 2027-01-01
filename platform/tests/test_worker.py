import os
import re
import subprocess
import sys
from pathlib import Path

from agent_reliability_poc.store import Store
from agent_reliability_poc.worker import run_once

ROOT = Path(__file__).resolve().parents[2]
V5_ROOT = ROOT


def test_worker_persists_prepared_effect_and_real_local_http_response(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(V5_ROOT / "src"))
    service = subprocess.Popen([sys.executable, "-m", "agent_test_replay.http_cli", "serve", "--port", "0"],
                               cwd=V5_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        base = re.search(r"http://127\.0\.0\.1:\d+", service.stdout.readline()).group(0)
        scope = "worker-test-scope"
        task = {"task_key": "reserve", "kind": "reservation_create", "depends_on": [],
                "input": {"base_url": base, "mode": "normal", "scope": scope,
                          "sku": "synthetic-slot", "quantity": 1, "tool_call_id": "worker-call-1",
                          "idempotency_key": "worker-call-1"}}
        with Store(tmp_path / "worker.sqlite3") as store:
            run_id = store.create_run("worker-test", "1", [task])
        result = run_once(tmp_path / "worker.sqlite3", "worker-one", run_id, "reserve", lease_seconds=2)
        assert result["claimed"] is True
        assert result["execution_status"] == "FAILED"
        assert result["success"] is False
        assert result["error"]["type"] == "UnexpectedHTTPStatus"
        with Store(tmp_path / "worker.sqlite3") as store:
            snapshot = store.get_run(run_id)
            assert snapshot["tasks"][0]["status"] == "FAILED"
            assert snapshot["effects"][0]["state"] == "COMMITTED"
            assert snapshot["effects"][0]["result"]["http_status"] == 503
    finally:
        service.terminate()
        service.wait(timeout=5)


def test_policy_denied_is_failed_and_cli_does_not_return_success(tmp_path):
    database = tmp_path / "denied.sqlite3"
    with Store(database) as store:
        run_id = store.create_run("policy-denial", "1", [
            {"task_key": "policy", "kind": "policy_check", "depends_on": [],
             "input": {"quantity": 2, "capacity": 1, "rule_version": "test-v1"}}
        ])
    candidate_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=str(candidate_root / "src"))
    completed = subprocess.run([sys.executable, "-m", "agent_reliability_poc.worker", "--db", str(database),
                                "--run-id", run_id, "--worker-id", "deny-worker", "--task-key", "policy"],
                               cwd=candidate_root, env=env, capture_output=True, text=True, encoding="utf-8", check=False)
    assert completed.returncode == 4
    payload = __import__("json").loads(completed.stdout)
    assert payload["success"] is False and payload["execution_status"] == "FAILED"
    with Store(database) as store:
        snapshot = store.get_run(run_id)
        assert snapshot["status"] == "FAILED"
        assert snapshot["tasks"][0]["status"] == "FAILED"
