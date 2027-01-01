from agent_reliability_poc.actual_run_checker import validate_binding
import pytest

CREATE = {"scope": "run-a", "call_id": "create-a"}
QUERY = {"scope": "run-a", "call_id": "query-a"}
OBSERVED = {"scope": "run-a", "create_call_id": "create-a", "query_call_id": "query-a"}

@pytest.mark.parametrize("create,query,observed,expected", [
    (CREATE, QUERY, OBSERVED, True),
    (CREATE, QUERY, {**OBSERVED, "create_call_id": "query-a", "query_call_id": "create-a"}, False),
    (CREATE, {**QUERY, "scope": "run-b"}, OBSERVED, False),
    (CREATE, QUERY, {**OBSERVED, "scope": "run-b"}, False),
    (CREATE, QUERY, {**OBSERVED, "query_call_id": ""}, False),
    (CREATE, CREATE, {**OBSERVED, "query_call_id": "create-a"}, False),
    (CREATE, QUERY, {**OBSERVED, "extra": 1}, False),
    (CREATE, QUERY, {**OBSERVED, "query_call_id": 1}, False),
])
def test_binding(create, query, observed, expected):
    assert validate_binding(create, query, observed) is expected
