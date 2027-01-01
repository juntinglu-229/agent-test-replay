"""Deterministic no-LLM multi-tool workflow for the synthetic reservation target."""

from dataclasses import replace
from uuid import uuid4

from .core import Run, Scenario, TraceStep, UnableToDetermine
from .adapter_registry import adapter_for


def run_deterministic_reservation_agent(scenario: Scenario) -> tuple[Scenario, Run]:
    """Execute inventory -> reserve -> conditional retry -> inventory, capturing actual calls."""
    if scenario.target_id not in {"http-reservation-faulty", "http-reservation-normal"}:
        raise ValueError("deterministic reservation workflow requires the synthetic reservation target")
    operations = list(scenario.operations)
    if len(operations) != 4:
        raise ValueError("reservation workflow requires the four-operation tool plan")
    before, first_reserve, retry_reserve, after = operations
    if (before.payload.get("tool_name") != "inventory.check"
            or first_reserve.payload.get("tool_name") != "inventory.reserve"
            or retry_reserve.payload.get("tool_name") != "inventory.reserve"
            or after.payload.get("tool_name") != "inventory.check"
            or first_reserve.payload.get("tool_call_id") != retry_reserve.payload.get("tool_call_id")):
        raise ValueError("reservation retry plan must preserve tool identity and call ID")

    adapter = adapter_for(scenario)
    try:
        adapter.validate(scenario)
        adapter.prepare(scenario.initial_fixture)
        steps: list[TraceStep] = []
        results = {}
        executed = []

        def call(operation):
            result = adapter.execute(operation, results)
            results[operation.operation_id] = result
            executed.append(operation)
            steps.append(TraceStep(operation.operation_id, operation.kind, "OK", result=result))
            return result

        current_operation = before
        try:
            call(current_operation)
            current_operation = first_reserve
            first = call(current_operation)
            if first.get("http_status") in {408, 429, 500, 502, 503, 504}:
                current_operation = retry_reserve
                call(current_operation)
            current_operation = after
            call(current_operation)
        except Exception as exc:
            steps.append(TraceStep(current_operation.operation_id, current_operation.kind, "ERROR",
                                   error=f"{type(exc).__name__}: {exc}"))

        captured_scenario = replace(scenario, operations=tuple(executed))
        try:
            violations = adapter.check(captured_scenario.constraint_ids)
        except UnableToDetermine:
            violations = ()
            status = "INDETERMINATE"
        else:
            status = "ERROR" if steps and steps[-1].outcome == "ERROR" else "VIOLATION" if violations else "PASSED"
        fingerprint = adapter.fingerprint(captured_scenario, tuple(steps), violations) if violations else ()
        run = Run(str(uuid4()), captured_scenario.scenario_id, captured_scenario.target_id,
                  captured_scenario.adapter_version, captured_scenario.seed, status,
                  tuple(steps), adapter.events(), adapter.snapshot(), violations, fingerprint)
        return captured_scenario, run
    finally:
        adapter.close()
