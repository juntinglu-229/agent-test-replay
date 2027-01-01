from agent_reliability_poc.workflow import make_reservation_tasks


def test_reservation_workflow_has_parallel_prechecks_and_reuses_one_call_id():
    tasks = make_reservation_tasks("normal", "http://127.0.0.1:8767", "scope-test")
    by_key = {task["task_key"]: task for task in tasks}
    assert by_key["policy"]["depends_on"] == []
    assert by_key["inventory_before"]["depends_on"] == []
    assert set(by_key["reserve"]["depends_on"]) == {"policy", "inventory_before"}
    assert by_key["reserve"]["input"]["tool_call_id"] == by_key["reserve"]["input"]["idempotency_key"]
    assert by_key["inventory_after"]["depends_on"] == ["reserve"]
