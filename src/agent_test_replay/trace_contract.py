"""Versioned, integrity-checked trace bundles and run comparison."""
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .core import Run

TRACE_VERSION = 1

def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

def export_trace(run: Run, path: str | Path, metadata: dict | None = None) -> dict:
    body = {"trace_version": TRACE_VERSION, "run": asdict(run), "metadata": metadata or {}}
    body["sha256"] = hashlib.sha256(_canonical(body)).hexdigest()
    Path(path).write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return body

def import_trace(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if type(data) is not dict or set(data) != {"trace_version", "run", "metadata", "sha256"}:
        raise ValueError("invalid trace bundle fields")
    if data["trace_version"] != TRACE_VERSION:
        raise ValueError("unsupported trace version")
    if type(data["run"]) is not dict or type(data["metadata"]) is not dict:
        raise ValueError("invalid trace contents")
    unsigned = {key: data[key] for key in ("trace_version", "run", "metadata")}
    if data["sha256"] != hashlib.sha256(_canonical(unsigned)).hexdigest():
        raise ValueError("trace integrity check failed")
    required = {"run_id", "scenario_id", "target_id", "adapter_version", "seed", "status", "steps", "events", "final_state", "violations", "fingerprint"}
    if set(data["run"]) != required or type(data["run"]["steps"]) is not list or type(data["run"]["events"]) is not list:
        raise ValueError("invalid run schema")
    return data

def compare_runs(baseline: dict, candidate: dict) -> dict:
    def normalize(run: dict) -> dict:
        return {"target_id": run["target_id"], "status": run["status"], "fingerprint": run["fingerprint"],
                "violations": run["violations"],
                "steps": [{"kind": s["kind"], "outcome": s["outcome"], "result": s.get("result", {}), "error": s.get("error")} for s in run["steps"]]}
    left, right = normalize(baseline), normalize(candidate)
    return {"same_failure": baseline["status"] == candidate["status"] == "VIOLATION" and baseline["fingerprint"] == candidate["fingerprint"],
            "status_changed": left["status"] != right["status"],
            "fingerprint_changed": left["fingerprint"] != right["fingerprint"],
            "baseline": left, "candidate": right}
