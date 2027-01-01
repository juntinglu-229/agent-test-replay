from .models import OrderStatus, ReservationStatus
from .store import Store


def check_invariants(store: Store) -> list[str]:
    """Inspect persisted state without invoking business operations."""
    db = store.connection
    violations: list[str] = []
    rows = db.execute("""
        SELECT o.id, o.status AS order_status, r.status AS reservation_status
        FROM orders o LEFT JOIN reservations r ON r.order_id = o.id
    """).fetchall()
    expected = {
        OrderStatus.PENDING_PAYMENT: ReservationStatus.HELD,
        OrderStatus.PAID: ReservationStatus.COMMITTED,
        OrderStatus.CANCELLED: ReservationStatus.RELEASED,
    }
    for row in rows:
        if row["order_status"] not in expected or row["reservation_status"] != expected.get(row["order_status"]):
            violations.append(f"STATE_PAIR:{row['id']}")
    for row in db.execute("""
        SELECT order_id FROM payment_attempts WHERE status = 'SUCCEEDED'
        GROUP BY order_id HAVING COUNT(*) > 1
    """):
        violations.append(f"MULTIPLE_SUCCESSFUL_PAYMENTS:{row['order_id']}")
    for row in db.execute("""
        SELECT o.id FROM orders o JOIN payment_attempts p ON p.order_id = o.id
        WHERE o.status = 'CANCELLED' AND p.status = 'SUCCEEDED'
        AND NOT EXISTS (SELECT 1 FROM events e WHERE e.order_id = o.id
                        AND e.event_type = 'PAYMENT_SUCCEEDED'
                        AND e.outcome = 'RECONCILIATION_REQUIRED')
    """):
        violations.append(f"MISSING_RECONCILIATION:{row['id']}")
    return violations
