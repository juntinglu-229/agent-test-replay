import pytest

from agent_reliability_poc.p3_config import EXPECTED_INVARIANTS
from agent_reliability_poc.p3_runner import run_configured_case


@pytest.mark.parametrize("mode,capacity,quantity,expected_qa,expected_booked", [
    ("normal", 2, 2, "PASS", 2),
    ("faulty", 8, 3, "FAIL", 6),
    ("faulty", 2, 1, "FAIL", 2),
])
def test_configured_case_runs_real_workers_and_binds_qa_to_config(
        tmp_path, mode, capacity, quantity, expected_qa, expected_booked):
    config = {"schema_version": 1, "name": f"{mode}-{capacity}-{quantity}", "mode": mode,
              "capacity": capacity, "quantity": quantity, "invariants": list(EXPECTED_INVARIANTS)}
    result = run_configured_case(tmp_path / "run.sqlite3", tmp_path / "evidence", config, lease_seconds=0.8)
    assert result["expectation_met"] is True
    assert result["booked"] == expected_booked
    assert result["qa"]["qa_status"] == expected_qa
    assert result["qa"]["run_id"] == result["run_id"]
    assert result["qa"]["scenario_sha256"] == result["scenario_sha256"]
    assert result["qa"]["checks"]["actual_run_evidence"]["scenario_binding_verified"] is True
    assert result["worker_a_killed"]["marker"]["status"] == 503
    assert result["takeover"]["result"]["fence"] == 2
