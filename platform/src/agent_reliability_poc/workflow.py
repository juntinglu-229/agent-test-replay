"""Versioned synthetic reservation workflow definition."""
from __future__ import annotations

import re
from urllib.parse import urlsplit
from uuid import uuid4


def make_reservation_tasks(mode: str, base_url: str, scope: str | None = None,
                           capacity: int = 1, quantity: int = 1,
                           scenario_name: str | None = None,
                           scenario_sha256: str | None = None) -> list[dict]:
    if mode not in {"normal", "faulty"}:
        raise ValueError("mode must be normal or faulty")
    if type(capacity) is not int or not 1 <= capacity <= 8 or type(quantity) is not int or not 1 <= quantity <= capacity:
        raise ValueError("capacity or quantity is outside the supported synthetic range")
    if scenario_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", scenario_sha256):
        raise ValueError("invalid scenario hash")
    parsed = urlsplit(base_url)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port is None or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("base_url must be a local HTTP origin")
    run_scope = scope or f"poc-{uuid4()}"
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", run_scope):
        raise ValueError("invalid synthetic run scope")
    reserve_call_id = f"reserve-{run_scope}"
    binding = {"scenario_name": scenario_name, "scenario_sha256": scenario_sha256}
    return [
        {"task_key": "policy", "kind": "policy_check", "depends_on": [],
         "input": {"capacity": capacity, "quantity": quantity, "rule_version": "reservation-policy-v1", **binding}},
        {"task_key": "inventory_before", "kind": "inventory_read", "depends_on": [],
         "input": {"base_url": base_url, "mode": mode, "scope": run_scope,
                   "sku": "synthetic-slot", "tool_call_id": f"inventory-before-{run_scope}", **binding}},
        {"task_key": "reserve", "kind": "reservation_create", "depends_on": ["policy", "inventory_before"],
         "input": {"base_url": base_url, "mode": mode, "scope": run_scope, "sku": "synthetic-slot",
                   "quantity": quantity, "tool_call_id": reserve_call_id, "idempotency_key": reserve_call_id, **binding}},
        {"task_key": "inventory_after", "kind": "inventory_read", "depends_on": ["reserve"],
         "input": {"base_url": base_url, "mode": mode, "scope": run_scope,
                   "sku": "synthetic-slot", "tool_call_id": f"inventory-after-{run_scope}", **binding}},
    ]
