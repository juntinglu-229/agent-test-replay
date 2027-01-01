from fastapi.testclient import TestClient

from agent_reliability_poc.api import create_app
from agent_reliability_poc.store import Store


def test_versioned_api_is_local_read_only_and_survives_reopen(tmp_path):
    database = tmp_path / "api.sqlite3"
    with Store(database) as store:
        run_id = store.create_run("api-test", "1", [
            {"task_key": "policy", "kind": "policy_check", "depends_on": [], "input": {}}
        ])
    client = TestClient(create_app(database))
    health = client.get("/v1/health")
    assert health.status_code == 200 and health.json()["status"] == "ok"
    result = client.get(f"/v1/runs/{run_id}")
    assert result.status_code == 200 and result.json()["run_id"] == run_id
    assert client.post(f"/v1/runs/{run_id}").status_code == 405
    assert client.get("/v1/runs/missing").status_code == 404
