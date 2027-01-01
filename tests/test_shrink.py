from dataclasses import replace
from pathlib import Path

import pytest

from agent_test_replay.replay import execute_fresh, load_scenario
from agent_test_replay.shrink import shrink


SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "late_payment_noisy_fault.json"


def test_block_then_single_reduction_preserves_same_failure():
    result = shrink(load_scenario(SAMPLE))
    assert len(result.original.operations) == 6
    assert [op.operation_id for op in result.reduced.operations] == ["create", "start", "cancel", "late-callback"]
    assert any(a.decision == "KEEP_REMOVAL" and len(a.removed) > 1 for a in result.attempts)
    assert not result.exhausted
    assert execute_fresh(result.reduced).fingerprint == result.fingerprint
    for op in result.reduced.operations:
        candidate = replace(result.reduced, operations=tuple(x for x in result.reduced.operations if x != op))
        try:
            run = execute_fresh(candidate)
        except ValueError:
            continue
        assert run.fingerprint != result.fingerprint


def test_budget_and_nonfailure_rejection():
    result = shrink(load_scenario(SAMPLE), max_attempts=1)
    assert result.exhausted
    assert len(result.attempts) == 1
    normal = SAMPLE.with_name("late_payment_normal.json")
    with pytest.raises(ValueError, match="violation"):
        shrink(load_scenario(normal))
