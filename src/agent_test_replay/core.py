"""Small, domain-independent scenario execution contract."""

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol
from uuid import uuid4


@dataclass(frozen=True)
class Operation:
    operation_id: str
    kind: str
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    target_id: str
    adapter_version: str
    seed: int
    initial_fixture: Mapping[str, Any]
    operations: tuple[Operation, ...]
    constraint_ids: tuple[str, ...]
    constraint_version: str = "1"
    faults: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TraceStep:
    operation_id: str
    kind: str
    outcome: str
    result: Mapping[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    trace_id: str
    kind: str
    occurred_at: str
    received_at: str
    outcome: str
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Run:
    run_id: str
    scenario_id: str
    target_id: str
    adapter_version: str
    seed: int
    status: str
    steps: tuple[TraceStep, ...]
    events: tuple[EventRecord, ...]
    final_state: Mapping[str, Any]
    violations: tuple[str, ...]
    fingerprint: tuple[str, ...] = ()


class TargetAdapter(Protocol):
    target_id: str
    version: str

    def validate(self, scenario: Scenario) -> None: ...
    def prepare(self, fixture: Mapping[str, Any]) -> None: ...
    def execute(self, operation: Operation, results: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any]: ...
    def events(self) -> tuple[EventRecord, ...]: ...
    def snapshot(self) -> Mapping[str, Any]: ...
    def check(self, constraint_ids: tuple[str, ...]) -> tuple[str, ...]: ...
    def fingerprint(self, scenario: Scenario, steps: tuple[TraceStep, ...],
                    violations: tuple[str, ...]) -> tuple[str, ...]: ...


class UnableToDetermine(RuntimeError):
    """The target ran, but an asserted state cannot be observed reliably."""


def run_scenario(scenario: Scenario, adapter: TargetAdapter) -> Run:
    """Validate before side effects; keep domain logic inside the adapter."""
    if not scenario.scenario_id or not scenario.target_id or scenario.seed < 0:
        raise ValueError("invalid scenario identity or seed")
    if scenario.target_id != adapter.target_id or scenario.adapter_version != adapter.version:
        raise ValueError("target or adapter version mismatch")
    ids = [op.operation_id for op in scenario.operations]
    if any(not op.operation_id or not op.kind for op in scenario.operations) or len(ids) != len(set(ids)):
        raise ValueError("operation IDs must be unique and nonempty")
    adapter.validate(scenario)
    adapter.prepare(scenario.initial_fixture)
    steps: list[TraceStep] = []
    results: dict[str, Mapping[str, Any]] = {}
    for op in scenario.operations:
        try:
            result = adapter.execute(op, results)
        except Exception as exc:
            steps.append(TraceStep(op.operation_id, op.kind, "ERROR", error=f"{type(exc).__name__}: {exc}"))
            break
        results[op.operation_id] = result
        steps.append(TraceStep(op.operation_id, op.kind, "OK", result=result))
    try:
        violations = adapter.check(scenario.constraint_ids)
    except UnableToDetermine:
        violations = ()
        status = "INDETERMINATE"
    else:
        status = "ERROR" if steps and steps[-1].outcome == "ERROR" else "VIOLATION" if violations else "PASSED"
    fingerprint = adapter.fingerprint(scenario, tuple(steps), violations) if violations else ()
    return Run(str(uuid4()), scenario.scenario_id, scenario.target_id, scenario.adapter_version, scenario.seed,
               status, tuple(steps), adapter.events(), adapter.snapshot(), violations, fingerprint)
