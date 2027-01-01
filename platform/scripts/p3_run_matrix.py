"""Run the frozen eight-case P3 configuration matrix with real worker processes."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent_reliability_poc.p3_config import EXPECTED_INVARIANTS
from agent_reliability_poc.p3_runner import run_configured_case

CASES = [
    ("normal-cap1-qty1", "normal", 1, 1),
    ("normal-cap2-qty1", "normal", 2, 1),
    ("normal-cap2-qty2", "normal", 2, 2),
    ("normal-cap8-qty8", "normal", 8, 8),
    ("fault-cap1-qty1", "faulty", 1, 1),
    ("fault-cap2-qty1", "faulty", 2, 1),
    ("fault-cap2-qty2", "faulty", 2, 2),
    ("fault-cap8-qty3", "faulty", 8, 3),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    records = []
    for name, mode, capacity, quantity in CASES:
        scenario = {"schema_version": 1, "name": name, "mode": mode, "capacity": capacity,
                    "quantity": quantity, "invariants": list(EXPECTED_INVARIANTS)}
        record = run_configured_case(out / name / "workflow.sqlite3", out / name, scenario, lease_seconds=0.8)
        records.append(record)
        print(json.dumps({"name": name, "run_id": record["run_id"], "qa": record["qa"]["qa_status"],
                          "booked": record["booked"], "run_status": record["run_status"],
                          "expectation_met": record["expectation_met"]}), flush=True)
    summary = {"contract_version": "p3-config-matrix-v1", "planned_cases": len(CASES),
               "completed_cases": len(records), "normal_passes": sum(r["qa"]["qa_status"] == "PASS" for r in records),
               "faults_blocked": sum(r["qa"]["qa_status"] == "FAIL" for r in records),
               "unique_run_ids": len({r["run_id"] for r in records}),
               "all_expectations_met": len(records) == len(CASES) and all(r["expectation_met"] for r in records),
               "case_summaries": [{"name": r["scenario"]["name"], "scenario_sha256": r["scenario_sha256"],
                                   "run_id": r["run_id"], "mode": r["scenario"]["mode"],
                                   "capacity": r["scenario"]["capacity"], "quantity": r["scenario"]["quantity"],
                                   "booked": r["booked"], "qa": r["qa"]["qa_status"],
                                   "run_status": r["run_status"], "expectation_met": r["expectation_met"]}
                                  for r in records]}
    (out / "matrix-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if summary["all_expectations_met"] else 1)


if __name__ == "__main__":
    main()
