import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from agent_test_replay.replay import execute_fresh, load_scenario, replay, record
from agent_test_replay.workbench import RunStore

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


@pytest.mark.parametrize("sample", ["late_payment_fault.json", "document_fault.json"])
def test_ten_independent_replays_have_stable_fingerprint(tmp_path, sample):
    path = tmp_path / f"{sample}.record.json"
    first = record(load_scenario(SAMPLES / sample), path)
    outcomes = [replay(path) for _ in range(10)]
    assert all(same and run.fingerprint == first.fingerprint for run, same in outcomes)


def test_different_failures_never_share_fingerprint():
    order = execute_fresh(load_scenario(SAMPLES / "late_payment_fault.json"))
    document = execute_fresh(load_scenario(SAMPLES / "document_fault.json"))
    assert order.fingerprint and document.fingerprint
    assert order.fingerprint != document.fingerprint


def test_corrupt_record_is_rejected(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text('{broken', encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        replay(path)


def test_failed_run_does_not_poison_next_run():
    base = load_scenario(SAMPLES / "document_normal.json")
    bad = replace(base, adapter_version="unknown")
    with pytest.raises(ValueError):
        execute_fresh(bad)
    assert execute_fresh(base).status == "PASSED"


def test_concurrent_workbench_history_isolation(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    scenarios = [load_scenario(SAMPLES / "late_payment_fault.json"),
                 load_scenario(SAMPLES / "document_fault.json")] * 10
    def task(scenario):
        run = execute_fresh(scenario)
        return store.save("concurrent", scenario, {"status": run.status, "fingerprint": run.fingerprint})
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(task, scenarios))
    assert len(set(ids)) == 20
    history = store.history()
    assert len(history) == 20
    assert {item["target_id"] for item in history} == {"order-sample", "document-rest"}
