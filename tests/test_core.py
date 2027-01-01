import pytest

from agent_test_replay.core import Operation, Scenario, run_scenario
from agent_test_replay.order_adapter import OrderAdapter


def scenario(*operations):
    return Scenario("s1", "order-sample", "1", 42, {"sku": "sku", "available": 2},
                    operations, ("ORDER_STATE",))


def test_shared_runner_records_order_trace_and_state():
    adapter = OrderAdapter()
    try:
        run = run_scenario(scenario(
            Operation("c", "create_order", {"sku": "sku", "quantity": 1, "amount_cents": 500, "key": "c"}),
            Operation("p", "start_payment", {"order_ref": "c", "key": "p"}),
            Operation("cb", "payment_callback", {"attempt_ref": "p", "succeeded": True}),
        ), adapter)
        assert run.status == "PASSED"
        assert [step.operation_id for step in run.steps] == ["c", "p", "cb"]
        assert len(run.events) == 3
        assert run.run_id
        assert all(event.event_id and event.trace_id for event in run.events)
        assert run.final_state["orders"][0]["status"] == "PAID"
        assert run.violations == ()
    finally:
        adapter.close()


def test_invalid_reference_rejected_before_side_effects():
    adapter = OrderAdapter()
    try:
        with pytest.raises(ValueError, match="reference"):
            run_scenario(scenario(Operation("p", "start_payment", {"order_ref": "missing", "key": "p"})), adapter)
        assert adapter.snapshot()["inventory"] == []
    finally:
        adapter.close()


def test_operation_error_is_recorded_and_stops_execution():
    adapter = OrderAdapter()
    try:
        run = run_scenario(scenario(
            Operation("c", "create_order", {"sku": "sku", "quantity": 3, "amount_cents": 500, "key": "c"}),
            Operation("p", "start_payment", {"order_ref": "c", "key": "p"}),
        ), adapter)
        assert run.status == "ERROR"
        assert len(run.steps) == 1
        assert run.steps[0].error.startswith("ConflictError:")
        assert run.final_state["orders"] == []
        assert run.final_state["inventory"][0]["available"] == 2
    finally:
        adapter.close()


def test_wrong_adapter_version_rejected():
    adapter = OrderAdapter()
    try:
        wrong = Scenario("s", adapter.target_id, "2", 1, {}, (), adapter.constraints)
        with pytest.raises(ValueError, match="version"):
            run_scenario(wrong, adapter)
    finally:
        adapter.close()
