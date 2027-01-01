from datetime import datetime, timezone
from uuid import uuid4

from .models import OperationResult, OrderStatus, PaymentStatus, ReservationStatus
from .store import Store


class ConflictError(ValueError):
    pass


def _event(db, trace_id: str, order_id: str, kind: str, key: str | None, outcome: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (str(uuid4()), trace_id, order_id, kind, now, now, key, outcome),
    )


class OrderService:
    def __init__(self, store: Store) -> None:
        self.store = store

    def create_order(self, sku: str, quantity: int, amount_cents: int, key: str,
                     trace_id: str | None = None, fail_after_reserve: bool = False) -> OperationResult:
        if not sku or quantity <= 0 or amount_cents <= 0 or not key:
            raise ValueError("sku, quantity, amount and idempotency key must be valid")
        with self.store.transaction() as db:
            old = db.execute("SELECT * FROM orders WHERE create_key = ?", (key,)).fetchone()
            if old:
                if (old["sku"], old["quantity"], old["amount_cents"]) != (sku, quantity, amount_cents):
                    raise ConflictError("idempotency key reused with different order details")
                return OperationResult(old["id"], old["status"], True)
            changed = db.execute(
                "UPDATE inventory SET available = available - ? WHERE sku = ? AND available >= ?",
                (quantity, sku, quantity),
            ).rowcount
            if changed != 1:
                raise ConflictError("sku missing or insufficient inventory")
            if fail_after_reserve:
                raise RuntimeError("injected failure after reservation")
            order_id = str(uuid4())
            db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, 0)",
                       (order_id, key, sku, quantity, amount_cents, OrderStatus.PENDING_PAYMENT))
            db.execute("INSERT INTO reservations VALUES (?, ?, ?)",
                       (str(uuid4()), order_id, ReservationStatus.HELD))
            _event(db, trace_id or order_id, order_id, "ORDER_CREATED", key, "APPLIED")
            return OperationResult(order_id, OrderStatus.PENDING_PAYMENT)

    def start_payment(self, order_id: str, key: str, trace_id: str | None = None) -> OperationResult:
        if not key:
            raise ValueError("idempotency key required")
        with self.store.transaction() as db:
            old = db.execute("SELECT * FROM payment_attempts WHERE start_key = ?", (key,)).fetchone()
            if old:
                if old["order_id"] != order_id:
                    raise ConflictError("idempotency key reused for another order")
                return OperationResult(old["id"], old["status"], True)
            order = db.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not order or order["status"] != OrderStatus.PENDING_PAYMENT:
                raise ConflictError("order is not pending payment")
            pending = db.execute(
                "SELECT 1 FROM payment_attempts WHERE order_id = ? AND status = ?",
                (order_id, PaymentStatus.PENDING),
            ).fetchone()
            if pending:
                raise ConflictError("order already has a pending payment attempt")
            attempt_id = str(uuid4())
            db.execute("INSERT INTO payment_attempts VALUES (?, ?, ?, ?)",
                       (attempt_id, order_id, key, PaymentStatus.PENDING))
            _event(db, trace_id or order_id, order_id, "PAYMENT_STARTED", key, "APPLIED")
            return OperationResult(attempt_id, PaymentStatus.PENDING)

    def payment_callback(self, attempt_id: str, succeeded: bool,
                         trace_id: str | None = None) -> OperationResult:
        target = PaymentStatus.SUCCEEDED if succeeded else PaymentStatus.FAILED
        with self.store.transaction() as db:
            attempt = db.execute("SELECT * FROM payment_attempts WHERE id = ?", (attempt_id,)).fetchone()
            if not attempt:
                raise ConflictError("payment attempt missing")
            order_id = attempt["order_id"]
            if attempt["status"] != PaymentStatus.PENDING:
                if attempt["status"] != target:
                    raise ConflictError("conflicting payment callback")
                return OperationResult(order_id, "ALREADY_PROCESSED", True)
            db.execute("UPDATE payment_attempts SET status = ? WHERE id = ?", (target, attempt_id))
            if not succeeded:
                _event(db, trace_id or order_id, order_id, "PAYMENT_FAILED", attempt_id, "APPLIED")
                return OperationResult(order_id, "PAYMENT_FAILED")
            changed = db.execute(
                "UPDATE orders SET status = ?, version = version + 1 WHERE id = ? AND status = ?",
                (OrderStatus.PAID, order_id, OrderStatus.PENDING_PAYMENT),
            ).rowcount
            if changed:
                reserved = db.execute("UPDATE reservations SET status = ? WHERE order_id = ? AND status = ?",
                                      (ReservationStatus.COMMITTED, order_id, ReservationStatus.HELD)).rowcount
                if reserved != 1:
                    raise RuntimeError("missing held reservation")
                outcome = "PAID"
            else:
                outcome = "RECONCILIATION_REQUIRED"
            _event(db, trace_id or order_id, order_id, "PAYMENT_SUCCEEDED", attempt_id, outcome)
            return OperationResult(order_id, outcome)

    def cancel_order(self, order_id: str, trace_id: str | None = None) -> OperationResult:
        with self.store.transaction() as db:
            order = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not order:
                raise ConflictError("order missing")
            if order["status"] == OrderStatus.CANCELLED:
                return OperationResult(order_id, OrderStatus.CANCELLED, True)
            if order["status"] != OrderStatus.PENDING_PAYMENT:
                raise ConflictError("paid order cannot be cancelled")
            db.execute("UPDATE orders SET status = ?, version = version + 1 WHERE id = ?",
                       (OrderStatus.CANCELLED, order_id))
            released = db.execute("UPDATE reservations SET status = ? WHERE order_id = ? AND status = ?",
                                  (ReservationStatus.RELEASED, order_id, ReservationStatus.HELD)).rowcount
            if released != 1:
                raise RuntimeError("missing held reservation")
            db.execute("UPDATE inventory SET available = available + ? WHERE sku = ?",
                       (order["quantity"], order["sku"]))
            _event(db, trace_id or order_id, order_id, "ORDER_CANCELLED", None, "APPLIED")
            return OperationResult(order_id, OrderStatus.CANCELLED)
