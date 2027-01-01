from agent_test_replay.experiment import CANDIDATES_PER_SEED, evaluate


def test_baseline_protocol_counts_invalid_and_stays_within_budget():
    for target in ("order-sample", "document-rest"):
        for method in ("hand", "template"):
            result = evaluate(method, target, 11)
            assert len(result["records"]) == CANDIDATES_PER_SEED
            assert result["actions_used"] <= result["action_budget"]
            assert result["model_calls"] == 0
            assert result["valid_count"] == CANDIDATES_PER_SEED


def test_agent_method_requires_real_model_object():
    try:
        evaluate("agent", "order-sample", 11)
        assert False
    except ValueError as exc:
        assert "requires a model" in str(exc)
