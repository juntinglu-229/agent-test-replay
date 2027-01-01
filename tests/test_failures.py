import pytest

from agent_test_replay.checker import check_invariants
from agent_test_replay.service import ConflictError, OrderService
from agent_test_replay.store import Store


def test_create_failure_rolls_back_reservation():
    store = Store()
    try:
        store.seed_inventory("sku", 1)
        service = OrderService(store)
        with pytest.raises(RuntimeError, match="injected failure"):
            service.create_order("sku", 1, 500, "key", fail_after_reserve=True)
        assert store.connection.execute("SELECT available FROM inventory").fetchone()[0] == 1
        assert store.connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        assert store.connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0
        assert check_invariants(store) == []
    finally:
        store.close()


def test_key_reuse_with_other_payload_is_rejected():
    store = Store()
    try:
        store.seed_inventory("sku", 2)
        service = OrderService(store)
        service.create_order("sku", 1, 500, "key")
        with pytest.raises(ConflictError):
            service.create_order("sku", 2, 500, "key")
        assert store.connection.execute("SELECT available FROM inventory").fetchone()[0] == 1
    finally:
        store.close()


def test_checker_detects_invalid_state_pair():
    store = Store()
    try:
        store.seed_inventory("sku", 1)
        order = OrderService(store).create_order("sku", 1, 500, "key")
        store.connection.execute("UPDATE reservations SET status = 'RELEASED' WHERE order_id = ?",
                                 (order.entity_id,))
        assert check_invariants(store) == [f"STATE_PAIR:{order.entity_id}"]
    finally:
        store.close()
