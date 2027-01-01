import pytest

from agent_reliability_poc.p3_config import EXPECTED_INVARIANTS, scenario_sha256
from agent_reliability_poc.store import Store


def test_fixed_fixture_or_unbound_evidence_cannot_mark_configured_run_success(tmp_path):
    scenario = {"schema_version": 1, "name": "gate", "mode": "normal", "capacity": 1,
                "quantity": 1, "invariants": list(EXPECTED_INVARIANTS)}
    with Store(tmp_path / "gate.sqlite3") as store:
        run_id = store.create_run("configured", "1", [
            {"task_key": "only", "kind": "policy_check", "depends_on": [], "input": {}}
        ])
        claim = store.claim_task("worker", run_id=run_id, task_key="only", lease_seconds=1)
        assert claim and store.finish_task("worker", claim["task_id"], claim["fence"], {"done": True})
        fake_fixed_fixture = {"run_id": run_id, "scenario": scenario, "scenario_sha256": scenario_sha256(scenario),
                              "contract_version": "p3-configured-current-run-v1", "qa_status": "PASS",
                              "checks": {"fixed_sample_replay": {"qa_status": "PASS"}}}
        with pytest.raises(RuntimeError):
            store.record_qa(run_id, "p3-configured-current-run-v1", "PASS", fake_fixed_fixture)
        assert store.get_run(run_id)["status"] == "QA_PENDING"
