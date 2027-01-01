"""Execute one validated P3 scenario using real P1 Worker processes."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .actual_run_checker import check_actual_run
from .p3_config import scenario_sha256, validate_scenario
from .p3_target import ConfiguredReservationTarget
from .runner import ROOT, _crash_after_external_response, _run_worker
from .store import Store
from .workflow import make_reservation_tasks


def run_configured_case(db_path: str | Path, evidence_dir: str | Path,
                        scenario: object, lease_seconds: float = 0.8) -> dict:
    config = validate_scenario(scenario)
    if not 0.2 <= lease_seconds <= 30:
        raise ValueError("lease duration must be 0.2 through 30 seconds")
    digest = scenario_sha256(config)
    evidence = Path(evidence_dir).resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    database = Path(db_path).resolve()
    started = time.perf_counter()
    target = ConfiguredReservationTarget(config["mode"], config["capacity"])
    try:
        specs = make_reservation_tasks(config["mode"], target.base_url, capacity=config["capacity"],
                                       quantity=config["quantity"], scenario_name=config["name"],
                                       scenario_sha256=digest)
        with Store(database) as store:
            run_id = store.create_run("configured-synthetic-reservation", "1", specs)
            pre_results = []
            for worker_id, task_key in (("p3-policy", "policy"), ("p3-inventory-before", "inventory_before")):
                result = _run_worker(database, run_id, worker_id, task_key, lease_seconds)
                if result["return_code"] != 0 or not result["result"].get("success"):
                    raise RuntimeError(f"configured precheck failed: {task_key}")
                pre_results.append(result)
            crash = _crash_after_external_response(database, run_id, "p3-worker-a", "reserve",
                                                    lease_seconds, evidence / "external-commit-marker.json")
            current = store.get_run(run_id)
            reserve_task = next(task for task in current["tasks"] if task["task_key"] == "reserve")
            time.sleep(max(0.0, reserve_task["lease_until"] - time.time()) + 0.08)
            takeover = _run_worker(database, run_id, "p3-worker-b", "reserve", lease_seconds)
            verify = _run_worker(database, run_id, "p3-inventory-after", "inventory_after", lease_seconds)
            if (takeover["return_code"] != 0 or verify["return_code"] != 0
                    or not takeover["result"].get("success") or not verify["result"].get("success")):
                raise RuntimeError("configured recovery worker did not complete successfully")
            snapshot = store.get_run(run_id)
            inputs = [task["input"] for task in snapshot["tasks"]]
            binding_ok = all(item.get("scenario_name") == config["name"]
                             and item.get("scenario_sha256") == digest for item in inputs)
            actual = check_actual_run(snapshot, f"{target.base_url}/{config['mode']}")
            actual["scenario_binding_verified"] = binding_ok
            actual["scenario_sha256"] = digest
            if not binding_ok:
                actual["qa_status"] = "UNKNOWN"
                actual["error_code"] = "scenario_hash_binding_mismatch"
            qa = {"run_id": run_id, "scenario_sha256": digest, "scenario": config,
                  "contract_version": "p3-configured-current-run-v1", "qa_status": actual["qa_status"],
                  "checks": {"actual_run_evidence": actual}}
            store.record_qa(run_id, "p3-configured-current-run-v1", actual["qa_status"], qa)
            final = store.get_run(run_id)
            after = next(task["result"] for task in final["tasks"] if task["task_key"] == "inventory_after")
            booked = after["body"]["reserved"]
            expected_status = "PASS" if config["mode"] == "normal" else "FAIL"
            expected_booked = config["quantity"] if config["mode"] == "normal" else 2 * config["quantity"]
            result = {"contract_version": "p3-configured-run-v1", "scenario": config,
                      "scenario_sha256": digest, "run_id": run_id, "target": "local_synthetic_only",
                      "booked": booked, "worker_a_killed": crash, "takeover": takeover,
                      "precheck_workers": pre_results, "verify_worker": verify,
                      "tasks": final["tasks"], "attempts": final["attempts"],
                      "effects": final["effects"], "audit_events": final["audit_events"],
                      "qa": qa, "run_status": final["status"],
                      "expectation_met": (actual["qa_status"] == expected_status and booked == expected_booked
                                          and final["status"] == ("SUCCEEDED" if expected_status == "PASS" else "BLOCKED")),
                      "elapsed_seconds": round(time.perf_counter() - started, 6)}
            temporary = evidence / "result.tmp"
            temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(evidence / "result.json")
            return result
    finally:
        target.close()
