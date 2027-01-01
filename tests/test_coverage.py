from dataclasses import replace
from pathlib import Path

from agent_test_replay.coverage import CoverageGuide
from agent_test_replay.replay import load_scenario
from agent_test_replay.shrink import shrink

SAMPLES = Path(__file__).resolve().parents[1] / "samples"

def test_coverage_guide_prefers_unseen_operations_and_is_deterministic():
    normal = load_scenario(SAMPLES / "document_normal.json")
    fault = load_scenario(SAMPLES / "late_payment_fault.json")
    guide = CoverageGuide()
    guide.observe(__import__("agent_test_replay.replay", fromlist=["execute_fresh"]).execute_fresh(normal))
    candidates = [replace(fault, scenario_id="order-a"), replace(normal, scenario_id="doc-b")]
    first = guide.rank(candidates)
    second = guide.rank(candidates)
    assert first[0].scenario.target_id == "order-sample"
    assert [x.score for x in first] == [x.score for x in second]

def test_shrinker_records_dependency_rejections_and_keeps_failure():
    noisy = load_scenario(SAMPLES / "document_noisy_fault.json")
    result = shrink(noisy)
    assert result.reduced.operations[-1].operation_id == "stale-write"
    assert result.fingerprint
    assert any(a.decision == "INVALID_DEPENDENCY" for a in result.attempts)
