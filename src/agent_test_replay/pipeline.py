"""Deterministic integration demo. Fixed responses are not model results."""

import json
from dataclasses import asdict
from pathlib import Path

from .agent import diagnose, generate_candidate
from .experiment import SAMPLES
from .replay import load_scenario, record, replay
from .shrink import shrink


class FixedResponseModel:
    model_id = "fixed-response-test-double"

    def __init__(self, response: str) -> None:
        self.response = response

    def complete(self, prompt: str) -> str:
        return self.response


def demo_pipeline(target_id: str, output_dir: str | Path) -> dict:
    files = {"order-sample": "late_payment_noisy_fault.json",
             "document-rest": "document_noisy_fault.json"}
    if target_id not in files:
        raise ValueError("unknown demo target")
    base = load_scenario(SAMPLES / files[target_id])
    operations = [asdict(op) for op in base.operations]
    generated = generate_candidate(FixedResponseModel(json.dumps({"operations": operations})),
                                   base, max_actions=10)
    if generated.scenario is None:
        raise RuntimeError("fixed response rejected")
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    record_path = directory / f"{target_id}-record.json"
    run = record(generated.scenario, record_path)
    replayed, same = replay(record_path)
    reduced = shrink(generated.scenario)
    if target_id == "document-rest":
        event = next(event for event in run.events if event.trace_id == "stale-write")
        answer = {"constraint_id": "STALE_WRITE_ACCEPTED", "failed_operation_id": "stale-write",
                  "event_ids": [event.event_id], "root_cause": "stale version write accepted",
                  "unknown": False, "missing_evidence": None}
    else:
        answer = {"constraint_id": None, "failed_operation_id": None, "event_ids": [],
                  "root_cause": None, "unknown": True,
                  "missing_evidence": "successful payment state has no matching reconciliation event"}
    diagnosis = diagnose(FixedResponseModel(json.dumps(answer)), run)
    summary = {"target_id": target_id, "model_id": FixedResponseModel.model_id,
               "model_result_class": "TEST_DOUBLE_NOT_REAL_AGENT", "generated_valid": True,
               "run_status": run.status, "fingerprint": run.fingerprint, "replayed_same_failure": same,
               "replay_status": replayed.status, "original_length": len(base.operations),
               "reduced_length": len(reduced.reduced.operations), "shrink_attempts": len(reduced.attempts),
               "diagnosis": asdict(diagnosis), "record_path": record_path.name}
    (directory / f"{target_id}-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                                        encoding="utf-8")
    return summary
