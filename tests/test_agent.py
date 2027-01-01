import json
from pathlib import Path

from agent_test_replay.agent import diagnose, generate_candidate, validate_diagnosis
from agent_test_replay.replay import execute_fresh, load_scenario


SAMPLES = Path(__file__).resolve().parents[1] / "samples"


class FixedModel:
    model_id = "fixed-response-test-double"

    def __init__(self, responses):
        self.responses = iter(responses)
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return next(self.responses)


def _operations(sample):
    return json.dumps({"operations": [dict(operation_id=op.operation_id, kind=op.kind, payload=dict(op.payload))
                                      for op in sample.operations]})


def test_candidate_generation_for_both_targets_without_fault_hint():
    for filename in ("late_payment_fault.json", "document_fault.json"):
        base = load_scenario(SAMPLES / filename)
        model = FixedModel([_operations(base)])
        result = generate_candidate(model, base, max_actions=10)
        assert result.scenario is not None
        assert result.calls == 1
        assert "omit_reconciliation_event" not in model.prompts[0]
        assert "allow_stale_write" not in model.prompts[0]
        assert execute_fresh(result.scenario).status == "VIOLATION"


def test_invalid_candidate_retries_and_no_side_effects():
    base = load_scenario(SAMPLES / "document_fault.json")
    model = FixedModel(['{"operations": [{"operation_id": "bad", "kind": "delete_document", "payload": {"document_ref": "missing"}}]}',
                        _operations(base)])
    result = generate_candidate(model, base, max_actions=10, max_calls=2)
    assert result.calls == 2 and result.scenario is not None
    assert len(result.failures) == 1
    injected = FixedModel(['{"operations": [], "faults": {"allow_stale_write": true}}'])
    rejected = generate_candidate(injected, base, max_actions=4, max_calls=1)
    assert rejected.scenario is None and rejected.calls == 1


def test_diagnosis_references_are_checked_and_unknown_allowed():
    run = execute_fresh(load_scenario(SAMPLES / "document_fault.json"))
    event_id = next(event.event_id for event in run.events if event.trace_id == "stale-write")
    raw = json.dumps({"constraint_id": "STALE_WRITE_ACCEPTED", "failed_operation_id": "stale-write",
                      "event_ids": [event_id], "root_cause": "stale version accepted", "unknown": False,
                      "missing_evidence": None})
    assert diagnose(FixedModel([raw]), run).root_cause == "stale version accepted"
    wrong = json.loads(raw)
    wrong["event_ids"] = ["invented"]
    try:
        validate_diagnosis(json.dumps(wrong), run)
        assert False, "unknown evidence should fail"
    except ValueError:
        pass
    unrelated = json.loads(raw)
    unrelated["event_ids"] = [next(event.event_id for event in run.events if event.trace_id == "create")]
    try:
        validate_diagnosis(json.dumps(unrelated), run)
        assert False, "unrelated event should fail"
    except ValueError:
        pass
    unknown = {"constraint_id": None, "failed_operation_id": None, "event_ids": [],
               "root_cause": None, "unknown": True, "missing_evidence": "no causal event"}
    assert validate_diagnosis(json.dumps(unknown), run).unknown
