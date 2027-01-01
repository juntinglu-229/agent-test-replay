import pytest

from agent_test_replay.checker import check_invariants
from agent_test_replay.service import ConflictError, OrderService
from agent_test_replay.store import Store


@pytest.fixture
def setup():
    store = Store()
    store.seed_inventory("sku", 2)
    yield store, OrderService(store)
    store.close()


def test_payment_confirms_once(setup):
    store, service = setup
    order = service.create_order("sku", 1, 500, "create")
    attempt = service.start_payment(order.entity_id, "pay")
    assert service.payment_callback(attempt.entity_id, True).outcome == "PAID"
    assert service.payment_callback(attempt.entity_id, True).repeated
    assert service.create_order("sku", 1, 500, "create").repeated
    assert store.connection.execute("SELECT available FROM inventory").fetchone()[0] == 1
    assert store.connection.execute("SELECT version FROM orders").fetchone()[0] == 1
    assert check_invariants(store) == []


def test_cancel_releases_and_late_payment_needs_reconciliation(setup):
    store, service = setup
    order = service.create_order("sku", 1, 500, "create")
    attempt = service.start_payment(order.entity_id, "pay")
    service.cancel_order(order.entity_id)
    assert service.cancel_order(order.entity_id).repeated
    assert service.payment_callback(attempt.entity_id, True).outcome == "RECONCILIATION_REQUIRED"
    assert store.connection.execute("SELECT available FROM inventory").fetchone()[0] == 2
    assert check_invariants(store) == []


def test_failed_payment_can_retry(setup):
    store, service = setup
    order = service.create_order("sku", 1, 500, "create")
    first = service.start_payment(order.entity_id, "pay-1")
    with pytest.raises(ConflictError):
        service.start_payment(order.entity_id, "pay-2")
    service.payment_callback(first.entity_id, False)
    second = service.start_payment(order.entity_id, "pay-2")
    service.payment_callback(second.entity_id, True)
    assert check_invariants(store) == []


def test_conflicting_terminal_operation(setup):
    store, service = setup
    order = service.create_order("sku", 1, 500, "create")
    attempt = service.start_payment(order.entity_id, "pay")
    service.payment_callback(attempt.entity_id, True)
    with pytest.raises(ConflictError):
        service.cancel_order(order.entity_id)
    assert check_invariants(store) == []
