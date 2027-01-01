import json
from pathlib import Path

import pytest

from agent_test_replay.replay import execute_fresh, load_scenario
from agent_test_replay.trace_contract import compare_runs, export_trace, import_trace

SAMPLES = Path(__file__).resolve().parents[1] / "samples"

def test_trace_roundtrip_integrity_and_version(tmp_path):
    run = execute_fresh(load_scenario(SAMPLES / "document_fault.json"))
    path = tmp_path / "trace.json"
    exported = export_trace(run, path, {"scenario_seed": run.seed, "adapter_version": run.adapter_version})
    imported = import_trace(path)
    assert imported["sha256"] == exported["sha256"]
    assert imported["run"]["fingerprint"] == list(run.fingerprint)
    changed = json.loads(path.read_text(encoding="utf-8")); changed["run"]["status"] = "PASSED"
    path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        import_trace(path)

def test_compare_same_and_different_failures(tmp_path):
    a = execute_fresh(load_scenario(SAMPLES / "document_fault.json"))
    b = execute_fresh(load_scenario(SAMPLES / "document_fault.json"))
    c = execute_fresh(load_scenario(SAMPLES / "late_payment_fault.json"))
    pa, pb, pc = (tmp_path / n for n in ("a.json", "b.json", "c.json"))
    export_trace(a, pa); export_trace(b, pb); export_trace(c, pc)
    assert compare_runs(import_trace(pa)["run"], import_trace(pb)["run"])["same_failure"]
    assert not compare_runs(import_trace(pa)["run"], import_trace(pc)["run"])["same_failure"]
