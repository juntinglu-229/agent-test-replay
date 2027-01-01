from dataclasses import replace

from agent_test_replay.benchmark_v3 import fault_catalog
from agent_test_replay.benchmark_v4 import (_canonical_fingerprints,
                                            generate_constrained_candidates, protocol)
from agent_test_replay.replay import execute_fresh, load_scenario


def _safe_proposals(case, seed):
    injected = load_scenario(case["fault_sample"])
    generation_view = replace(injected, adapter_version="1", faults={})
    proposals = generate_constrained_candidates(generation_view, seed=seed, count=5)
    executed = [replace(proposal, scenario=replace(proposal.scenario,
                                                  adapter_version=injected.adapter_version,
                                                  faults=injected.faults))
                for proposal in proposals]
    return injected, generation_view, proposals, executed


def test_constrained_candidates_obey_runtime_preconditions_in_both_targets():
    for case in fault_catalog():
        for seed in (101, 202, 303):
            _, generation_view, proposals, candidates = _safe_proposals(case, seed)
            assert len(candidates) == 5
            assert generation_view.faults == {}
            assert generation_view.adapter_version == "1"
            assert all(not proposal.scenario.faults and proposal.scenario.adapter_version == "1"
                       for proposal in proposals)
            for proposal in candidates:
                run = execute_fresh(proposal.scenario)
                assert run.status != "ERROR", (case["target_id"], seed,
                                                proposal.rules, run.steps)


def test_order_transition_rules_order_payment_cancel_and_callback_without_fault_labels():
    case = next(item for item in fault_catalog() if item["target_id"] == "order-sample")
    _, generation_view, proposals, candidates = _safe_proposals(case, seed=202)
    assert generation_view.faults == {}
    for proposal in proposals:
        positions = {operation.operation_id: index for index, operation in
                     enumerate(proposal.scenario.operations)}
        if {"start", "cancel"} <= positions.keys():
            assert positions["start"] < positions["cancel"]
        if {"cancel", "late-callback"} <= positions.keys():
            assert positions["cancel"] < positions["late-callback"]
        assert "expected_fingerprint" not in proposal.rules
        assert proposal.scenario.faults == {}


def test_v4_reuses_v3_seed_and_action_budget_for_four_methods():
    value = protocol()
    assert value["seeds"] == [101, 202, 303]
    assert value["methods"] == ["hand", "template", "coverage", "constrained"]
    assert value["candidates_per_seed"] == 5
    assert value["max_actions_per_seed"] == 50


def test_independent_scorer_normalizes_run_specific_operation_ids_after_execution():
    case = next(item for item in fault_catalog() if item["target_id"] == "order-sample")
    run = execute_fresh(load_scenario(case["fault_sample"]))
    steps = [{"operation_id": step.operation_id, "kind": step.kind} for step in run.steps]
    signatures = _canonical_fingerprints(list(run.fingerprint), steps)
    assert signatures == ["MISSING_RECONCILIATION|create_order|payment_callback"]
