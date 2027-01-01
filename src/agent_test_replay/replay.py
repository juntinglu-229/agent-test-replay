"""Versioned JSON recording and fresh-adapter replay."""

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .core import Operation, Run, Scenario, run_scenario
from .adapter_registry import adapter_for

RECORD_VERSION = 1


def _keys(value: Any, expected: set[str], label: str) -> dict:
    if type(value) is not dict or set(value) != expected:
        raise ValueError(f"invalid {label} fields")
    return value


def scenario_from_json(value: Any) -> Scenario:
    data = _keys(value, {"scenario_id", "target_id", "adapter_version", "constraint_version",
                         "seed", "initial_fixture", "operations", "constraint_ids", "faults"}, "scenario")
    for name in ("scenario_id", "target_id", "adapter_version", "constraint_version"):
        if type(data[name]) is not str or not data[name]:
            raise ValueError(f"invalid {name}")
    if type(data["seed"]) is not int or data["seed"] < 0:
        raise ValueError("invalid seed")
    if type(data["initial_fixture"]) is not dict or type(data["faults"]) is not dict:
        raise ValueError("invalid fixture or faults")
    if type(data["operations"]) is not list or type(data["constraint_ids"]) is not list:
        raise ValueError("invalid operations or constraints")
    if any(type(item) is not str for item in data["constraint_ids"]):
        raise ValueError("invalid constraint ID")
    operations = []
    for raw in data["operations"]:
        op = _keys(raw, {"operation_id", "kind", "payload"}, "operation")
        if type(op["operation_id"]) is not str or type(op["kind"]) is not str or type(op["payload"]) is not dict:
            raise ValueError("invalid operation values")
        operations.append(Operation(op["operation_id"], op["kind"], op["payload"]))
    return Scenario(data["scenario_id"], data["target_id"], data["adapter_version"], data["seed"],
                    data["initial_fixture"], tuple(operations), tuple(data["constraint_ids"]),
                    data["constraint_version"], data["faults"])


def execute_fresh(scenario: Scenario) -> Run:
    adapter = adapter_for(scenario)
    try:
        return run_scenario(scenario, adapter)
    finally:
        adapter.close()


def load_scenario(path: str | Path) -> Scenario:
    return scenario_from_json(json.loads(Path(path).read_text(encoding="utf-8")))


def record(scenario: Scenario, path: str | Path) -> Run:
    run = execute_fresh(scenario)
    payload = {"record_version": RECORD_VERSION, "scenario": asdict(scenario), "run": asdict(run)}
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return run


def replay(path: str | Path) -> tuple[Run, bool]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    data = _keys(payload, {"record_version", "scenario", "run"}, "record")
    if type(data["record_version"]) is not int or data["record_version"] != RECORD_VERSION:
        raise ValueError("unknown record version")
    scenario = scenario_from_json(data["scenario"])
    old = data["run"]
    if type(old) is not dict or old.get("scenario_id") != scenario.scenario_id:
        raise ValueError("invalid recorded run")
    if old.get("status") != "VIOLATION" or type(old.get("fingerprint")) is not list or not old["fingerprint"]:
        raise ValueError("record does not contain a constraint violation")
    run = execute_fresh(scenario)
    return run, run.status == "VIOLATION" and list(run.fingerprint) == old["fingerprint"]
