"""Strict schema and canonical hashing for user-configurable synthetic cases."""
from __future__ import annotations

import hashlib
import json

EXPECTED_INVARIANTS = ("capacity_not_exceeded", "retry_is_idempotent")
SCENARIO_FIELDS = {"schema_version", "name", "mode", "capacity", "quantity", "invariants"}


def validate_scenario(value: object) -> dict:
    if type(value) is not dict or set(value) != SCENARIO_FIELDS:
        raise ValueError("scenario_fields_invalid")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("scenario_version_unsupported")
    name = value["name"]
    if (type(name) is not str or not 1 <= len(name) <= 50
            or any(not char.isprintable() or char in "<>\\/" for char in name)):
        raise ValueError("scenario_name_invalid")
    if type(value["mode"]) is not str or value["mode"] not in {"normal", "faulty"}:
        raise ValueError("scenario_mode_invalid")
    capacity, quantity = value["capacity"], value["quantity"]
    if type(capacity) is not int or not 1 <= capacity <= 8:
        raise ValueError("scenario_capacity_out_of_range")
    if type(quantity) is not int or not 1 <= quantity <= capacity:
        raise ValueError("scenario_quantity_out_of_range")
    invariants = value["invariants"]
    if type(invariants) is not list or tuple(invariants) != EXPECTED_INVARIANTS:
        raise ValueError("scenario_invariants_unsupported")
    return {"schema_version": 1, "name": name, "mode": value["mode"],
            "capacity": capacity, "quantity": quantity,
            "invariants": list(EXPECTED_INVARIANTS)}


def canonical_scenario(value: object) -> bytes:
    validated = validate_scenario(value)
    return json.dumps(validated, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def scenario_sha256(value: object) -> str:
    return hashlib.sha256(canonical_scenario(value)).hexdigest()


def strict_json_loads(raw):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError("request_duplicate_key")
            result[key]=value
        return result
    return json.loads(raw,object_pairs_hook=unique)
