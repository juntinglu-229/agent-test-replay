from dataclasses import replace
from pathlib import Path

from agent_test_replay.benchmark_v3 import (audit_failure, fault_catalog, generate_candidates,
                                            protocol, run_benchmark)
from agent_test_replay.replay import execute_fresh, load_scenario


def test_fault_catalog_has_two_registered_faults_and_normal_controls():
    catalog = fault_catalog()
    assert {item["fault_id"] for item in catalog} == {
        "order-missing-reconciliation",
        "document-stale-write-accepted",
    }
    assert all(item["fault_sample"] and item["normal_sample"] for item in catalog)
    assert all(Path(item["fault_sample"]).is_file() for item in catalog)
    assert all(Path(item["normal_sample"]).is_file() for item in catalog)


def test_protocol_is_fixed_and_has_equal_bounded_candidate_budget():
    value = protocol()
    assert value["seeds"] == [101, 202, 303]
    assert value["methods"] == ["hand", "template", "coverage"]
    assert value["candidates_per_seed"] == 5
    assert value["max_actions_per_seed"] == 50


def test_local_benchmark_runs_faults_controls_replay_shrink_and_evidence():
    report = run_benchmark()
    assert report["model_calls"] == 0
    assert len(report["trials"]) == 18
    assert len(report["normal_controls"]) == 6
    assert report["normal_control_pass_rate"] == 1.0
    assert all(len(trial["candidates"]) == 5 for trial in report["trials"])
    assert all(trial["actions_used"] <= trial["action_budget"] for trial in report["trials"])
    detected = [trial for trial in report["trials"] if trial["fault_detected"]]
    assert detected
    assert all(trial["expected_fingerprint_match"] for trial in detected)
    assert all(trial["shrink"]["stable_replay"] for trial in detected)
    catalog = {case["fault_id"]: case for case in report["fault_catalog"]}
    for trial in detected:
        diagnosis = trial["diagnosis"]
        assert diagnosis["supported_count"] + diagnosis["unknown_count"] == len(diagnosis["items"])
        assert any(item.get("constraint_id") == catalog[trial["fault_id"]]["expected_constraint"]
                   and item["diagnosis"] == "SUPPORTED_CONSTRAINT_VIOLATION"
                   for item in diagnosis["items"])
    coverage = next(trial for trial in detected if trial["method"] == "coverage")
    assert "violation state/constraint observed" in coverage["feedback"][1]["selection_reason"]
    for trial in detected:
        for item in trial["diagnosis"]["items"]:
            assert set(item["event_ids"]).issubset(
                {event["event_id"] for event in item["event_snapshot"]}
            )


def test_evidence_audit_returns_unknown_when_trigger_trace_is_missing():
    case = fault_catalog()[0]
    scenario = load_scenario(case["fault_sample"])
    run = execute_fresh(scenario)
    missing_trace = replace(run, steps=())
    result = audit_failure(missing_trace, scenario)
    assert result["supported_count"] == 0
    assert result["unknown_count"] == 1
    assert result["items"][0]["diagnosis"] == "UNKNOWN"


def test_generated_candidates_keep_declared_references_before_dependents():
    scenario = load_scenario(fault_catalog()[1]["fault_sample"])
    candidates = generate_candidates(scenario, seed=707, count=5)
    assert len(candidates) == 5
    for candidate in candidates:
        prior = set()
        for operation in candidate.operations:
            reference = operation.payload.get("order_ref", operation.payload.get(
                "attempt_ref", operation.payload.get("document_ref")))
            assert reference is None or reference in prior
            prior.add(operation.operation_id)
