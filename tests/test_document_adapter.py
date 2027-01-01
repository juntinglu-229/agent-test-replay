from dataclasses import replace
from pathlib import Path

import pytest

from agent_test_replay.core import Operation
from agent_test_replay.replay import execute_fresh, load_scenario, record, replay
from agent_test_replay.shrink import shrink


SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_document_normal_contract_and_repeated_read():
    scenario = load_scenario(SAMPLES / "document_normal.json")
    repeat = Operation("repeat-read", "read_document", {"document_ref": "create", "expected_status": 200})
    scenario = replace(scenario, operations=scenario.operations[:2] + (repeat,) + scenario.operations[2:])
    run = execute_fresh(scenario)
    assert run.status == "PASSED"
    assert run.steps[0].result["status_code"] == 201
    assert run.steps[1].result["body"]["text"] == "draft"
    assert run.steps[2].result["status_code"] == 200
    by_id = {step.operation_id: step for step in run.steps}
    assert by_id["update"].result["body"]["version"] == 2
    assert by_id["read-updated"].result["body"]["text"] == "revision"
    assert by_id["invalid-create"].result["status_code"] == 400
    assert by_id["stale-write"].result["status_code"] == 409
    assert run.steps[-1].result["status_code"] == 404
    assert run.final_state["documents"] == {}


def test_document_injected_fault_replay_and_shrink(tmp_path):
    normal = execute_fresh(load_scenario(SAMPLES / "document_normal.json"))
    assert normal.status == "PASSED"
    path = tmp_path / "document-record.json"
    fault = record(load_scenario(SAMPLES / "document_fault.json"), path)
    assert fault.status == "VIOLATION"
    assert fault.fingerprint == ("STALE_WRITE_ACCEPTED|create|stale-write",)
    rerun, same = replay(path)
    assert same and rerun.fingerprint == fault.fingerprint
    result = shrink(load_scenario(SAMPLES / "document_noisy_fault.json"))
    assert [op.operation_id for op in result.reduced.operations] == ["create", "update", "stale-write"]
    assert execute_fresh(result.reduced).fingerprint == result.fingerprint
    assert not result.exhausted
    for op in result.reduced.operations:
        candidate = replace(result.reduced, operations=tuple(x for x in result.reduced.operations if x != op))
        try:
            candidate_run = execute_fresh(candidate)
        except ValueError:
            continue
        assert candidate_run.fingerprint != result.fingerprint


def test_invalid_document_operation_rejected():
    scenario = load_scenario(SAMPLES / "document_normal.json")
    bad = replace(scenario, operations=(Operation("bad", "create_document", {"text": ""}),))
    with pytest.raises(ValueError, match="text"):
        execute_fresh(bad)
