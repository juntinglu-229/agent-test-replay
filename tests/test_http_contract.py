import pytest
import json
from dataclasses import replace
from pathlib import Path

from agent_test_replay.core import Operation, Scenario
from agent_test_replay.http_contract import import_openapi, validate_target_spec
from agent_test_replay.replay import execute_fresh, record, replay
from agent_test_replay.reservation_service import SyntheticReservationService
from agent_test_replay.reservation_agent import run_deterministic_reservation_agent
from agent_test_replay.shrink import shrink


OPENAPI = Path(__file__).resolve().parents[1] / "samples" / "reservation-tools-openapi.json"


def _target(service, mode):
    target = import_openapi(OPENAPI.read_bytes(), f"http-reservation-{mode}",
                            f"Synthetic reservation {mode}", f"{service.base_url}/{mode}")
    target["tool_call_id_header"] = "X-Agent-Tool-Call-ID"
    target["run_scope_header"] = "X-ATR-Run-Scope"
    target["constraints"] = [
        {"constraint_id": "tool-first-attempt-503", "kind": "http_status",
         "operation_id": "reserve-first", "equals": 503},
        {"constraint_id": "tool-retry-200", "kind": "http_status",
         "operation_id": "reserve-retry", "equals": 200},
        {"constraint_id": "inventory-not-doubled", "kind": "json_equals",
         "operation_id": "inventory-after", "pointer": "/reserved", "equals": 1},
    ]
    return validate_target_spec(target)


def _scenario(target):
    operations = (
        Operation("inventory-before", "http_request", {
            "endpoint_id": "inventory-read", "path_params": {"sku": "synthetic-slot"},
            "query": {}, "body": None, "depends_on": [],
            "tool_call_id": "call-inventory-before", "tool_name": "inventory.check",
        }),
        Operation("reserve-first", "http_request", {
            "endpoint_id": "reservation-create-or-retry", "path_params": {}, "query": {},
            "body": {"sku": "synthetic-slot", "quantity": 1}, "depends_on": [],
            "tool_call_id": "call-reserve-1", "tool_name": "inventory.reserve",
        }),
        Operation("reserve-retry", "http_request", {
            "endpoint_id": "reservation-create-or-retry", "path_params": {}, "query": {},
            "body": {"sku": "synthetic-slot", "quantity": 1}, "depends_on": ["reserve-first"],
            "tool_call_id": "call-reserve-1", "tool_name": "inventory.reserve",
        }),
        Operation("inventory-after", "http_request", {
            "endpoint_id": "inventory-read", "path_params": {"sku": "synthetic-slot"},
            "query": {}, "body": None, "depends_on": ["reserve-retry"],
            "tool_call_id": "call-inventory-after", "tool_name": "inventory.check",
        }),
    )
    return Scenario("agent-reservation-retry", target["target_id"], "http-contract-v1", 101,
                    {"http_target": target}, operations,
                    tuple(rule["constraint_id"] for rule in target["constraints"]))


def test_openapi_import_is_offline_and_requires_explicit_loopback_base_url():
    document = {
        "openapi": "3.0.3",
        "paths": {
            "/items/{item_id}": {
                "get": {
                    "operationId": "readItem",
                    "parameters": [{"name": "item_id", "in": "path", "required": True}],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    target = import_openapi(document, "http-items", "Local items",
                            "http://127.0.0.1:8899/mock")
    assert target["base_url"] == "http://127.0.0.1:8899/mock"
    assert target["endpoints"][0]["method"] == "GET"
    assert target["endpoints"][0]["path_params"] == ["item_id"]
    with pytest.raises(ValueError, match="loopback"):
        validate_target_spec({**target, "base_url": "http://example.com"})


def test_openapi_import_rejects_external_refs_and_authentication_schemes():
    document = {
        "openapi": "3.0.3",
        "components": {"securitySchemes": {"apiKey": {"type": "apiKey", "in": "header", "name": "X-Key"}}},
        "paths": {"/items": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    with pytest.raises(ValueError, match="authentication"):
        import_openapi(document, "http-items", "Local items", "http://127.0.0.1:8899")


def test_real_http_agent_retry_trace_normal_control_replay_and_minimization(tmp_path):
    service = SyntheticReservationService()
    try:
        faulty = _scenario(_target(service, "faulty"))
        normal = _scenario(_target(service, "normal"))
        fault_run = execute_fresh(faulty)
        normal_run = execute_fresh(normal)
        assert fault_run.status == "VIOLATION"
        assert normal_run.status == "PASSED"
        reserve_events = [event for event in fault_run.events if event.details.get("tool_name") == "inventory.reserve"]
        assert [event.details["tool_call_id"] for event in reserve_events] == ["call-reserve-1", "call-reserve-1"]
        assert [event.outcome for event in reserve_events] == ["503", "201"]
        assert fault_run.final_state["http_responses"][-1]["body"]["reserved"] == 2
        path = tmp_path / "failure-record.json"
        record(faulty, path)
        replayed, same = replay(path)
        assert same and replayed.fingerprint == fault_run.fingerprint
        reduced = shrink(faulty)
        assert len(reduced.reduced.operations) == 3
        assert reduced.reduced.operations[0].operation_id == "reserve-first"
        assert execute_fresh(reduced.reduced).fingerprint == reduced.fingerprint
    finally:
        service.close()


def test_http_target_rejects_unlisted_path_params_and_undeclared_dependencies():
    service = SyntheticReservationService()
    try:
        target = _target(service, "faulty")
        scenario = _scenario(target)
        bad = replace(scenario, operations=(replace(scenario.operations[0],
                                                    payload={**scenario.operations[0].payload,
                                                             "path_params": {"other": "x"}}),
                                             *scenario.operations[1:]))
        with pytest.raises(ValueError, match="path parameter"):
            execute_fresh(bad)
        bad_header = replace(scenario, operations=(scenario.operations[0],
                                                   replace(scenario.operations[1],
                                                           payload={**scenario.operations[1].payload,
                                                                    "tool_call_id": "call-1\r\nX-Evil: yes"}),
                                                   *scenario.operations[2:]))
        with pytest.raises(ValueError, match="tool_call_id"):
            execute_fresh(bad_header)
    finally:
        service.close()


def test_deterministic_agent_records_actual_tool_calls_and_retry_decision():
    service = SyntheticReservationService()
    try:
        faulty = _scenario(_target(service, "faulty"))
        normal = _scenario(_target(service, "normal"))
        captured_fault, fault_run = run_deterministic_reservation_agent(faulty)
        captured_normal, normal_run = run_deterministic_reservation_agent(normal)
        assert fault_run.status == "VIOLATION"
        assert normal_run.status == "PASSED"
        assert [operation.operation_id for operation in captured_fault.operations] == [
            "inventory-before", "reserve-first", "reserve-retry", "inventory-after"]
        reserve_events = [event for event in fault_run.events if event.details.get("tool_name") == "inventory.reserve"]
        assert [event.details["tool_call_id"] for event in reserve_events] == ["call-reserve-1"] * 2
        assert [event.outcome for event in reserve_events] == ["503", "201"]
        assert fault_run.final_state["http_responses"][-1]["body"]["reserved"] == 2
        normal_reserve = [event for event in normal_run.events if event.details.get("tool_name") == "inventory.reserve"]
        assert [event.outcome for event in normal_reserve] == ["503", "200"]
        assert normal_run.final_state["http_responses"][-1]["body"]["reserved"] == 1
    finally:
        service.close()
