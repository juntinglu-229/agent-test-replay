from pathlib import Path

from agent_reliability_poc.runner import run_demo_pair
from agent_reliability_poc.actual_run_checker import check_actual_run

ROOT = Path(__file__).resolve().parents[2]
V5_ROOT = ROOT


def test_worker_crash_recovery_and_independent_replay_gate(tmp_path):
    result = run_demo_pair(tmp_path / "demo.sqlite3", tmp_path / "evidence", V5_ROOT, lease_seconds=0.8)
    assert result["all_expectations_met"] is True
    normal, faulty = result["cases"]
    assert normal["booked"] == 1 and normal["qa"]["qa_status"] == "PASS"
    assert faulty["booked"] == 2 and faulty["qa"]["qa_status"] == "FAIL"
    assert faulty["run_status"] == "BLOCKED"
    assert faulty["worker_a_killed"]["return_code"] != 0
    assert faulty["takeover"]["result"]["fence"] == 2
    assert isinstance(faulty["takeover"]["pid"], int)
    assert len(faulty["effects"]) == 1
    reserve_attempts = [attempt for attempt in faulty["attempts"]
                        if attempt["worker_id"] in {"faulty-worker-a", "faulty-worker-b"}]
    assert [attempt["fence"] for attempt in reserve_attempts] == [1, 2]
    assert [attempt["status"] for attempt in reserve_attempts] == ["LEASE_EXPIRED", "SUCCEEDED"]
    fixed = faulty["qa"]["checks"]["fixed_sample_replay"]
    actual = faulty["qa"]["checks"]["actual_run_evidence"]
    assert fixed["replay_matches"] is True
    assert len(fixed["fingerprint"]) == 2
    assert fixed["target"] == "fixed_fixture_contract_not_current_run"
    assert actual["run_id"] == faulty["run_id"]
    assert actual["qa_status"] == "FAIL"
    assert actual["observed"]["inventory"]["reserved"] == 2
    assert faulty["qa"]["run_id"] == faulty["run_id"]
    assert (tmp_path / "evidence" / "demo-result.json").is_file()


def test_actual_run_evidence_mismatch_is_unknown_and_blocks_gate(tmp_path):
    result = check_actual_run({"run_id": "wrong-run", "tasks": []}, "http://127.0.0.1:8767/faulty")
    assert result["qa_status"] == "UNKNOWN"
    assert result["error_code"] == "actual_run_evidence_mismatch"
