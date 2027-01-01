import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from agent_test_replay.replay import execute_fresh, load_scenario, record, replay, scenario_from_json
from agent_test_replay.core import UnableToDetermine, run_scenario
from agent_test_replay.order_adapter import OrderAdapter


SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_normal_and_injected_failure(tmp_path):
    normal = execute_fresh(load_scenario(SAMPLES / "late_payment_normal.json"))
    assert normal.status == "PASSED"
    assert normal.violations == ()
    assert normal.final_state["orders"][0]["status"] == "CANCELLED"
    assert normal.final_state["inventory"][0]["available"] == 2
    assert any(event.outcome == "RECONCILIATION_REQUIRED" for event in normal.events)

    path = tmp_path / "record.json"
    failed = record(load_scenario(SAMPLES / "late_payment_fault.json"), path)
    assert failed.status == "VIOLATION"
    assert failed.violations[0].startswith("MISSING_RECONCILIATION:")
    assert failed.fingerprint == ("MISSING_RECONCILIATION|create|late-callback",)
    assert not any(event.outcome == "RECONCILIATION_REQUIRED" for event in failed.events)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["record_version"] == 1
    assert len(saved["run"]["steps"]) == 4
    assert len(saved["run"]["events"]) == 3
    assert saved["scenario"]["constraint_version"] == "1"


def test_replay_ten_fresh_databases(tmp_path):
    path = tmp_path / "record.json"
    first = record(load_scenario(SAMPLES / "late_payment_fault.json"), path)
    assert first.status == "VIOLATION"
    runs = [replay(path) for _ in range(10)]
    assert all(same and run.status == "VIOLATION" for run, same in runs)
    assert all(run.fingerprint == first.fingerprint for run, _ in runs)
    assert len({run.final_state["orders"][0]["id"] for run, _ in runs}) == 10


def test_unknown_target_version_and_code_are_rejected(tmp_path):
    original = load_scenario(SAMPLES / "late_payment_fault.json")
    with pytest.raises(ValueError, match="unknown target"):
        execute_fresh(replace(original, target_id="other"))
    with pytest.raises(ValueError, match="version"):
        execute_fresh(replace(original, adapter_version="unknown"))
    raw = json.loads(json.dumps(asdict(original)))
    raw["operations"][0]["code"] = "print('unsafe')"
    with pytest.raises(ValueError, match="fields"):
        scenario_from_json(raw)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="fields"):
        load_scenario(path)


def test_other_failure_fingerprint_is_not_equal(tmp_path):
    path = tmp_path / "record.json"
    record(load_scenario(SAMPLES / "late_payment_fault.json"), path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["scenario"]["operations"][0]["operation_id"] = "other-create"
    payload["scenario"]["operations"][1]["payload"]["order_ref"] = "other-create"
    payload["scenario"]["operations"][2]["payload"]["order_ref"] = "other-create"
    path.write_text(json.dumps(payload), encoding="utf-8")
    run, same = replay(path)
    assert run.status == "VIOLATION"
    assert not same


def test_unobservable_constraint_is_indeterminate():
    class UnobservableOrderAdapter(OrderAdapter):
        def check(self, constraint_ids):
            raise UnableToDetermine("state unavailable")

    adapter = UnobservableOrderAdapter()
    try:
        run = run_scenario(load_scenario(SAMPLES / "late_payment_normal.json"), adapter)
        assert run.status == "INDETERMINATE"
        assert run.violations == ()
    finally:
        adapter.close()
