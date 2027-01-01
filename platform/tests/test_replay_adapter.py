import os
import json
import re
import subprocess
import sys
from pathlib import Path

from agent_reliability_poc import replay_adapter
from agent_reliability_poc.replay_adapter import run_replay

ROOT = Path(__file__).resolve().parents[2]
V5_ROOT = ROOT
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_read_only_v5_replay_cli_passes_normal_and_flags_duplicate_fault():
    env = dict(os.environ)
    env["PYTHONPATH"] = str(V5_ROOT / "src")
    service = subprocess.Popen([sys.executable, "-m", "agent_test_replay.http_cli", "serve", "--port", "0"],
                               cwd=V5_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = service.stdout.readline().strip()
        base = re.search(r"http://127\.0\.0\.1:\d+", line).group(0)
        normal = run_replay(FIXTURES / "replay-reservation-normal.json", base + "/normal", V5_ROOT)
        faulty = run_replay(FIXTURES / "replay-reservation-fault.json", base + "/faulty", V5_ROOT)
        assert normal["qa_status"] == "PASS" and normal["replay_matches"] is True
        assert normal["replay_status"] == "PASSED"
        assert faulty["qa_status"] == "FAIL" and faulty["replay_matches"] is True
        assert faulty["replay_status"] == "VIOLATION"
        assert "retry-does-not-double-reserve|inventory-after" in faulty["fingerprint"]
        assert faulty["return_code"] == 0
    finally:
        service.terminate()
        service.wait(timeout=5)


def test_replay_timeout_is_error_and_fixture_hash_mismatch_is_rejected(tmp_path, monkeypatch):
    package = FIXTURES / "replay-reservation-normal.json"
    monkeypatch.setattr(replay_adapter.subprocess, "run",
                        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("replay", 1)))
    timed_out = run_replay(package, "http://127.0.0.1:8767/normal", V5_ROOT, timeout_seconds=1)
    assert timed_out["qa_status"] == "ERROR"
    assert timed_out["error_code"] == "replay_timeout"

    copied = tmp_path / "replay-reservation-normal.json"
    copied.write_text(package.read_text(encoding="utf-8") + " ", encoding="utf-8")
    manifest = json.loads((FIXTURES / "source-manifest.json").read_text(encoding="utf-8"))
    (tmp_path / "source-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    rejected = run_replay(copied, "http://127.0.0.1:8767/normal", V5_ROOT)
    assert rejected["qa_status"] == "ERROR"
    assert rejected["error_code"] == "replay_dependency_hash_mismatch"


def test_replay_nonmatching_failure_is_unknown_not_pass_or_fail(monkeypatch):
    payload = {"status": "PASSED", "replay_matches": False, "run": {"fingerprint": [], "violations": []}}
    monkeypatch.setattr(replay_adapter.subprocess, "run",
                        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1,
                                                                            json.dumps(payload), ""))
    result = run_replay(FIXTURES / "replay-reservation-normal.json",
                        "http://127.0.0.1:8767/normal", V5_ROOT)
    assert result["qa_status"] == "UNKNOWN"


def test_public_manifest_cross_checkout_text_only_and_exact_paths(tmp_path):
    import shutil
    from agent_reliability_poc.replay_adapter import _verify_replay_source
    root=tmp_path/"replay";src=root/"src/agent_test_replay";src.mkdir(parents=True)
    for x in (V5_ROOT/"src/agent_test_replay").glob("*.py"):
        (src/x.name).write_bytes(x.read_bytes().replace(b"\r\n",b"\n"))
    fixtures=tmp_path/"fixtures";shutil.copytree(FIXTURES,fixtures);package=fixtures/"replay-reservation-normal.json"
    assert _verify_replay_source(package,root)
    target=src/"http_cli.py";original=target.read_bytes();target.write_bytes(original.replace(b"\n",b"\r\n"));assert _verify_replay_source(package,root)
    target.write_bytes(original+b"# changed\n");assert not _verify_replay_source(package,root);target.write_bytes(original)
    manifest=fixtures/"source-manifest.json";saved=manifest.read_bytes();d=json.loads(saved)
    d["frozen_python_source"].pop();manifest.write_text(json.dumps(d));assert not _verify_replay_source(package,root)
    manifest.write_bytes(saved);(src/"extra.py").write_text("pass");assert not _verify_replay_source(package,root);(src/"extra.py").unlink()
    manifest.write_bytes(saved);raw=package.read_bytes();package.write_bytes(raw.replace(b"\n",b"\r\n"));assert not _verify_replay_source(package,root)
