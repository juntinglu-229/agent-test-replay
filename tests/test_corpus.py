import json
from dataclasses import asdict
from pathlib import Path

import pytest

from agent_test_replay.corpus import batch_gate, export_failure, load_failure, write_junit
from agent_test_replay.replay import execute_fresh, load_scenario

SAMPLES = Path(__file__).resolve().parents[1] / "samples"

@pytest.mark.parametrize("name", ["late_payment_fault.json", "document_fault.json"])
def test_failure_package_replays_and_junit(tmp_path, name):
    scenario = load_scenario(SAMPLES / name); run = execute_fresh(scenario)
    package = tmp_path / name
    export_failure(asdict(scenario), asdict(run), package, {"unknown": True})
    assert load_failure(package)["fingerprint"] == list(run.fingerprint)
    report = batch_gate([package]); assert report["passed"]
    junit = tmp_path / "gate.xml"; write_junit(report, junit)
    assert b"testsuite" in junit.read_bytes()

def test_tampered_failure_package_fails_gate(tmp_path):
    scenario = load_scenario(SAMPLES / "document_fault.json"); run = execute_fresh(scenario)
    package = tmp_path / "bad.json"; export_failure(asdict(scenario), asdict(run), package)
    value = json.loads(package.read_text()); value["fingerprint"] = ["wrong"]
    package.write_text(json.dumps(value))
    report = batch_gate([package])
    assert not report["passed"] and report["results"][0]["status"] == "ERROR"
