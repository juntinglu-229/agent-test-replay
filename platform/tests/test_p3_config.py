import pytest

from agent_reliability_poc.p3_config import canonical_scenario, scenario_sha256, validate_scenario


def scenario(**overrides):
    value = {"schema_version": 1, "name": "Case 1", "mode": "normal", "capacity": 2,
             "quantity": 1, "invariants": ["capacity_not_exceeded", "retry_is_idempotent"]}
    value.update(overrides)
    return value


@pytest.mark.parametrize("mode,capacity,quantity", [
    ("normal", 1, 1), ("normal", 2, 1), ("normal", 2, 2), ("normal", 8, 8),
    ("faulty", 1, 1), ("faulty", 2, 1), ("faulty", 2, 2), ("faulty", 8, 3),
])
def test_eight_registered_business_combinations_validate(mode, capacity, quantity):
    value = validate_scenario(scenario(mode=mode, capacity=capacity, quantity=quantity))
    assert value["mode"] == mode and value["capacity"] == capacity and value["quantity"] == quantity


@pytest.mark.parametrize("change", [
    {"schema_version": True}, {"mode": "https://example.invalid"}, {"capacity": True},
    {"capacity": 9}, {"capacity": 0}, {"quantity": 3}, {"quantity": False},
    {"invariants": ["capacity_not_exceeded"]}, {"invariants": ["capacity_not_exceeded", "retry_is_idempotent", "custom"]},
    {"name": "bad/path"}, {"url": "http://127.0.0.1:8890"}, {"command": "python"}, {"code": "..."},
])
def test_unsupported_or_unsafe_configuration_is_rejected(change):
    with pytest.raises(ValueError):
        validate_scenario(scenario(**change))


def test_canonical_hash_ignores_object_key_order_but_binds_values():
    left = scenario()
    right = dict(reversed(list(left.items())))
    assert canonical_scenario(left) == canonical_scenario(right)
    assert scenario_sha256(left) == scenario_sha256(right)
    assert scenario_sha256(left) != scenario_sha256(scenario(quantity=2))
