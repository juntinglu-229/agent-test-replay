"""Order sample adapter. Domain types and SQL stay outside the common runner."""

from typing import Any, Mapping

from .checker import check_invariants
from .core import EventRecord, Operation, Scenario, TraceStep
from .service import OrderService
from .store import Store


class OrderAdapter:
    target_id = "order-sample"
    version = "1"
    constraints = ("ORDER_STATE",)

    def __init__(self) -> None:
        self.store = Store()
        self.service = OrderService(self.store)
        self._prepared = False

    def validate(self, scenario: Scenario) -> None:
        if scenario.constraint_version != "1" or scenario.faults:
            raise ValueError("unsupported order constraint version or fault configuration")
        if scenario.constraint_ids != self.constraints:
            raise ValueError("unsupported order constraints")
        fixture = scenario.initial_fixture
        if set(fixture) != {"sku", "available"} or not isinstance(fixture["sku"], str) or not fixture["sku"]:
            raise ValueError("invalid inventory fixture")
        if type(fixture["available"]) is not int or fixture["available"] < 0:
            raise ValueError("invalid inventory quantity")
        fields = {
            "create_order": {"sku", "quantity", "amount_cents", "key"},
            "start_payment": {"order_ref", "key"},
            "payment_callback": {"attempt_ref", "succeeded"},
            "cancel_order": {"order_ref"},
        }
        previous: dict[str, str] = {}
        for op in scenario.operations:
            if op.kind not in fields or set(op.payload) != fields[op.kind]:
                raise ValueError(f"invalid operation: {op.operation_id}")
            if op.kind == "create_order":
                if (not isinstance(op.payload["sku"], str) or not op.payload["sku"]
                        or type(op.payload["quantity"]) is not int or op.payload["quantity"] <= 0
                        or type(op.payload["amount_cents"]) is not int or op.payload["amount_cents"] <= 0
                        or not isinstance(op.payload["key"], str) or not op.payload["key"]):
                    raise ValueError("invalid create_order payload")
            else:
                ref = op.payload.get("order_ref", op.payload.get("attempt_ref"))
                required = "start_payment" if op.kind == "payment_callback" else "create_order"
                if not isinstance(ref, str) or previous.get(ref) != required:
                    raise ValueError(f"operation reference must point to a previous {required}")
                if op.kind == "start_payment" and (not isinstance(op.payload["key"], str) or not op.payload["key"]):
                    raise ValueError("invalid payment key")
                if op.kind == "payment_callback" and type(op.payload["succeeded"]) is not bool:
                    raise ValueError("invalid callback result")
            previous[op.operation_id] = op.kind

    def prepare(self, fixture: Mapping[str, Any]) -> None:
        if self._prepared:
            raise RuntimeError("adapter already used; create a fresh adapter for each run")
        self.store.seed_inventory(fixture["sku"], fixture["available"])
        self._prepared = True

    def execute(self, operation: Operation, results: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any]:
        p = operation.payload
        if operation.kind == "create_order":
            result = self.service.create_order(p["sku"], p["quantity"], p["amount_cents"], p["key"])
        elif operation.kind == "start_payment":
            result = self.service.start_payment(results[p["order_ref"]]["entity_id"], p["key"])
        elif operation.kind == "payment_callback":
            result = self.service.payment_callback(results[p["attempt_ref"]]["entity_id"], p["succeeded"])
        elif operation.kind == "cancel_order":
            result = self.service.cancel_order(results[p["order_ref"]]["entity_id"])
        else:
            raise ValueError(f"unsupported operation: {operation.kind}")
        return {"entity_id": result.entity_id, "outcome": str(result.outcome), "repeated": result.repeated}

    def events(self) -> tuple[EventRecord, ...]:
        rows = self.store.connection.execute("SELECT * FROM events ORDER BY rowid").fetchall()
        return tuple(EventRecord(
            row["id"], row["trace_id"], row["event_type"], row["occurred_at"],
            row["received_at"], row["outcome"],
            {"order_id": row["order_id"], "idempotency_key": row["idempotency_key"]},
        ) for row in rows)

    def snapshot(self) -> Mapping[str, Any]:
        db = self.store.connection
        return {
            "inventory": [dict(row) for row in db.execute("SELECT * FROM inventory ORDER BY sku")],
            "orders": [dict(row) for row in db.execute("SELECT * FROM orders ORDER BY id")],
            "reservations": [dict(row) for row in db.execute("SELECT * FROM reservations ORDER BY id")],
            "payment_attempts": [dict(row) for row in db.execute("SELECT * FROM payment_attempts ORDER BY id")],
        }

    def check(self, constraint_ids: tuple[str, ...]) -> tuple[str, ...]:
        if constraint_ids != self.constraints:
            raise ValueError("unsupported order constraints")
        return tuple(check_invariants(self.store))

    def fingerprint(self, scenario: Scenario, steps: tuple[TraceStep, ...],
                    violations: tuple[str, ...]) -> tuple[str, ...]:
        created = {step.result.get("entity_id"): step.operation_id for step in steps
                   if step.kind == "create_order" and step.outcome == "OK"}
        late = {step.result.get("entity_id"): step.operation_id for step in steps
                if step.kind == "payment_callback" and step.result.get("outcome") == "RECONCILIATION_REQUIRED"}
        result = []
        for violation in violations:
            kind, _, order_id = violation.partition(":")
            logical_target = created.get(order_id, "unmapped")
            trigger = late.get(order_id, "unknown") if kind == "MISSING_RECONCILIATION" else "unknown"
            result.append(f"{kind}|{logical_target}|{trigger}")
        return tuple(sorted(result))

    def close(self) -> None:
        self.store.close()
