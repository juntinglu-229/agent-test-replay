"""Model-facing candidate generation and evidence validation.

The model never supplies faults, constraints, target version or verdicts.
"""

import json
from dataclasses import dataclass, replace
from typing import Protocol

from .adapter_registry import adapter_for
from .core import Operation, Run, Scenario


CAPABILITIES = {
    "order-sample": {
        "operations": {
            "create_order": {"sku": "string", "quantity": "positive integer", "amount_cents": "positive integer", "key": "string"},
            "start_payment": {"order_ref": "prior create_order operation_id", "key": "string"},
            "cancel_order": {"order_ref": "prior create_order operation_id"},
            "payment_callback": {"attempt_ref": "prior start_payment operation_id", "succeeded": "boolean"},
        },
        "preconditions": ["Inventory must cover each held order", "Payment callback needs a started attempt"],
    },
    "document-rest": {
        "operations": {
            "create_document": {"text": "nonempty string"},
            "read_document": {"document_ref": "prior create_document operation_id", "expected_status": "200 or 404"},
            "update_document": {"document_ref": "prior create_document operation_id", "text": "nonempty string", "expected_version": "positive integer"},
            "delete_document": {"document_ref": "prior create_document operation_id"},
            "create_invalid_document": {"text": "empty string"},
        },
        "preconditions": ["Document references must point to a prior create", "Updates carry expected version"],
    },
}


class TextModel(Protocol):
    model_id: str

    def complete(self, prompt: str) -> str: ...


@dataclass(frozen=True)
class GenerationResult:
    scenario: Scenario | None
    calls: int
    failures: tuple[str, ...]


@dataclass(frozen=True)
class Diagnosis:
    constraint_id: str | None
    failed_operation_id: str | None
    event_ids: tuple[str, ...]
    root_cause: str | None
    unknown: bool
    missing_evidence: str | None


def _candidate(raw: str, base: Scenario, max_actions: int) -> Scenario:
    value = json.loads(raw)
    if type(value) is not dict or set(value) != {"operations"} or type(value["operations"]) is not list:
        raise ValueError("model output must contain only operations array")
    if not 1 <= len(value["operations"]) <= max_actions:
        raise ValueError("candidate exceeds action budget")
    operations = []
    for item in value["operations"]:
        if type(item) is not dict or set(item) != {"operation_id", "kind", "payload"}:
            raise ValueError("invalid operation fields")
        if type(item["operation_id"]) is not str or type(item["kind"]) is not str or type(item["payload"]) is not dict:
            raise ValueError("invalid operation values")
        operations.append(Operation(item["operation_id"], item["kind"], item["payload"]))
    return replace(base, operations=tuple(operations))


def generate_candidate(model: TextModel, base: Scenario, max_actions: int = 8,
                       max_calls: int = 2) -> GenerationResult:
    if max_actions < 1 or max_calls < 1:
        raise ValueError("budgets must be positive")
    if base.target_id not in CAPABILITIES:
        raise ValueError("unknown capability description")
    prompt = json.dumps({"task": "Return exactly one JSON object. No markdown fences, prose, explanations, extra keys, or duplicate operation IDs.",
                         "output_schema": {"operations": [{"operation_id": "step1", "kind": "operation_name",
                                                            "payload": {"field": "value"}}]},
                         "rules": ["Each operation object has exactly operation_id, kind, payload.",
                                   "payload keys and value types must exactly match the selected operation capability.",
                                   "References use an earlier operation_id of the required kind.",
                                   "Return between 1 and max_actions operations."],
                         "target_id": base.target_id, "capabilities": CAPABILITIES[base.target_id],
                         "initial_fixture": base.initial_fixture, "constraint_ids": base.constraint_ids,
                         "max_actions": max_actions}, ensure_ascii=False)
    failures = []
    for attempt in range(max_calls):
        try:
            raw = model.complete(prompt)
            candidate = _candidate(raw, base, max_actions)
            adapter = adapter_for(candidate)
            try:
                ids = [op.operation_id for op in candidate.operations]
                if len(ids) != len(set(ids)) or any(not item for item in ids):
                    raise ValueError("duplicate or empty operation ID")
                adapter.validate(candidate)
            finally:
                adapter.close()
            return GenerationResult(candidate, attempt + 1, tuple(failures))
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            failures.append(f"{type(exc).__name__}: {exc}")
        except Exception as exc:
            failures.append(f"model unavailable: {type(exc).__name__}")
            break
    return GenerationResult(None, len(failures), tuple(failures))


def validate_diagnosis(raw: str, run: Run) -> Diagnosis:
    raw = raw.strip()
    if raw.startswith("```json") and raw.endswith("```"):
        raw = raw[7:-3].strip()
    elif raw.startswith("```") and raw.endswith("```"):
        raw = raw[3:-3].strip()
    value = json.loads(raw)
    fields = {"constraint_id", "failed_operation_id", "event_ids", "root_cause", "unknown", "missing_evidence"}
    if type(value) is not dict or set(value) != fields:
        raise ValueError("invalid diagnosis fields")
    if type(value["unknown"]) is not bool or type(value["event_ids"]) is not list:
        raise ValueError("invalid diagnosis types")
    if any(type(item) is not str for item in value["event_ids"]):
        raise ValueError("invalid event reference")
    event_ids = {event.event_id for event in run.events}
    if not set(value["event_ids"]).issubset(event_ids):
        raise ValueError("diagnosis references unknown event")
    operation_ids = {step.operation_id for step in run.steps}
    if value["failed_operation_id"] is not None and value["failed_operation_id"] not in operation_ids:
        raise ValueError("diagnosis references unknown operation")
    constraint_kinds = {item.split(":", 1)[0] for item in run.violations}
    if value["constraint_id"] is not None and value["constraint_id"] not in constraint_kinds:
        raise ValueError("diagnosis references unknown constraint")
    for name in ("root_cause", "missing_evidence"):
        if value[name] is not None and type(value[name]) is not str:
            raise ValueError(f"invalid {name}")
    if not value["unknown"] and (run.status != "VIOLATION" or not value["constraint_id"]
                                 or not value["failed_operation_id"] or not value["root_cause"]
                                 or not value["event_ids"]):
        raise ValueError("unsupported diagnosis conclusion")
    if not value["unknown"] and not any(
        event.event_id in value["event_ids"] and event.trace_id == value["failed_operation_id"]
        for event in run.events
    ):
        raise ValueError("cited events do not include the failed operation")
    return Diagnosis(value["constraint_id"], value["failed_operation_id"],
                     tuple(value["event_ids"]), value["root_cause"], value["unknown"], value["missing_evidence"])


def diagnose(model: TextModel, run: Run) -> Diagnosis:
    prompt = json.dumps({"task": "Return exactly one JSON object with exactly these six keys: constraint_id, failed_operation_id, event_ids, root_cause, unknown, missing_evidence. No markdown or other text. Use only operation and event IDs in evidence. If evidence is insufficient, set unknown true, IDs and root_cause null or empty, and explain missing_evidence. Do not infer hidden expected labels.",
                         "required_schema": {"constraint_id": "string or null", "failed_operation_id": "string or null",
                                             "event_ids": ["existing event_id"], "root_cause": "string or null",
                                             "unknown": "boolean", "missing_evidence": "string or null"},
                         "run_status": run.status,
                         "steps": [{"operation_id": s.operation_id, "kind": s.kind, "outcome": s.outcome,
                                    "result": dict(s.result), "error": s.error} for s in run.steps],
                         "events": [{"event_id": e.event_id, "trace_id": e.trace_id, "kind": e.kind,
                                     "outcome": e.outcome, "details": dict(e.details)} for e in run.events]},
                        ensure_ascii=False, separators=(",", ":"))
    return validate_diagnosis(model.complete(prompt), run)
