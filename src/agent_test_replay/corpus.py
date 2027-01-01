"""Portable failure corpus packages and batch replay gate."""

import json
import zipfile
from pathlib import Path

from .replay import execute_fresh, scenario_from_json
from .trace_contract import TRACE_VERSION, export_trace, import_trace


def export_failure(scenario: dict, run: dict, path: str | Path, diagnosis: dict | None = None) -> None:
    if run.get("status") != "VIOLATION" or not run.get("fingerprint"):
        raise ValueError("failure package requires a constraint violation")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    bundle = {"package_version": 1, "trace_version": TRACE_VERSION, "scenario": scenario,
              "run": run, "fingerprint": run["fingerprint"], "diagnosis": diagnosis}
    bundle["replay_command"] = "python -m agent_test_replay.cli corpus-gate " + target.name
    target.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_failure(path: str | Path) -> dict:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    required = {"package_version", "trace_version", "scenario", "run", "fingerprint", "diagnosis", "replay_command"}
    if type(value) is not dict or set(value) != required or value["package_version"] != 1:
        raise ValueError("invalid failure package")
    scenario_from_json(value["scenario"])
    if value["fingerprint"] != value["run"].get("fingerprint"):
        raise ValueError("failure fingerprint mismatch")
    return value


def batch_gate(paths: list[str | Path]) -> dict:
    results = []
    for path in paths:
        try:
            package = load_failure(path)
            scenario = scenario_from_json(package["scenario"])
            run = execute_fresh(scenario)
            same = run.status == "VIOLATION" and list(run.fingerprint) == package["fingerprint"]
            results.append({"path": str(path), "status": "PASS" if same else "FAIL",
                            "actual_status": run.status, "expected_fingerprint": package["fingerprint"],
                            "actual_fingerprint": list(run.fingerprint)})
        except Exception as exc:
            results.append({"path": str(path), "status": "ERROR", "error": f"{type(exc).__name__}: {exc}"})
    return {"gate_version": 1, "passed": all(item["status"] == "PASS" for item in results),
            "total": len(results), "results": results}


def write_junit(report: dict, path: str | Path) -> None:
    import xml.etree.ElementTree as ET
    suite = ET.Element("testsuite", tests=str(report["total"]), failures=str(sum(x["status"] != "PASS" for x in report["results"])))
    for item in report["results"]:
        case = ET.SubElement(suite, "testcase", name=item["path"])
        if item["status"] != "PASS":
            failure = ET.SubElement(case, "failure", message=item["status"])
            failure.text = json.dumps(item, ensure_ascii=False)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)
