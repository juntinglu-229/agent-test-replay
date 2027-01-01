"""Run the local multi-process reservation recovery demonstration."""
from __future__ import annotations

import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from .actual_run_checker import check_actual_run
from .replay_adapter import run_replay
from .store import Store
from .workflow import make_reservation_tasks

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPLAY_ROOT = ROOT.parent


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start_replay_service(replay_root: Path):
    if not (replay_root / "src" / "agent_test_replay" / "http_cli.py").is_file():
        raise FileNotFoundError("frozen V5 Replay CLI is missing")
    port = _free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(replay_root / "src")
    process = subprocess.Popen([sys.executable, "-m", "agent_test_replay.http_cli", "serve", "--port", str(port)],
                               cwd=replay_root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8")
    lines: queue.Queue[str] = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        line = lines.get(timeout=10).strip()
    except queue.Empty:
        process.terminate()
        process.wait(timeout=5)
        raise RuntimeError("synthetic Replay service did not announce readiness")
    match = re.fullmatch(r"synthetic service ready at (http://127\.0\.0\.1:\d+)", line)
    if process.poll() is not None or match is None:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        stderr = process.stderr.read(2048)
        raise RuntimeError("synthetic Replay service failed to start: " + stderr[:200])
    return process, match.group(1)


def _worker_command(db_path: Path, run_id: str, worker_id: str, task_key: str,
                    lease_seconds: float, marker: Path | None = None) -> list[str]:
    command = [sys.executable, "-m", "agent_reliability_poc.worker", "--db", str(db_path),
               "--run-id", run_id, "--worker-id", worker_id, "--task-key", task_key,
               "--lease-seconds", str(lease_seconds)]
    if marker is not None:
        command.extend(("--pause-after-response-marker", str(marker)))
    return command


def _run_worker(db_path: Path, run_id: str, worker_id: str, task_key: str,
                lease_seconds: float) -> dict:
    process = subprocess.Popen(_worker_command(db_path, run_id, worker_id, task_key, lease_seconds),
                               cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        stdout, stderr = process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=5)
        raise TimeoutError(f"worker {worker_id} did not finish within 15 seconds")
    try:
        result = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"worker {worker_id} returned invalid JSON ({process.returncode})") from exc
    return {"pid": process.pid, "return_code": process.returncode, "result": result,
            "stderr_type": "empty" if not stderr else "non-empty"}


def _crash_after_external_response(db_path: Path, run_id: str, worker_id: str, task_key: str,
                                   lease_seconds: float, marker: Path) -> dict:
    marker.unlink(missing_ok=True)
    process = subprocess.Popen(_worker_command(db_path, run_id, worker_id, task_key, lease_seconds, marker),
                               cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if marker.exists():
            break
        if process.poll() is not None:
            raise RuntimeError(f"worker exited before external-response crash point: {process.returncode}")
        time.sleep(0.01)
    else:
        process.kill()
        process.wait(timeout=5)
        raise TimeoutError("worker did not reach post-response crash point")
    marker_data = json.loads(marker.read_text(encoding="utf-8"))
    process.kill()
    stdout, stderr = process.communicate(timeout=5)
    return {"pid": process.pid, "return_code": process.returncode, "marker": marker_data,
            "stdout": stdout, "stderr_type": "empty" if not stderr else "non-empty"}


def _run_case(store: Store, db_path: Path, base_url: str, replay_root: Path,
              evidence_dir: Path, mode: str, lease_seconds: float) -> dict:
    specs = make_reservation_tasks(mode, base_url)
    run_id = store.create_run("synthetic-reservation-retry", "1", specs)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    first_workers = []
    for worker_id, key in ((f"{mode}-policy", "policy"), (f"{mode}-inventory", "inventory_before")):
        proc = subprocess.Popen(_worker_command(db_path, run_id, worker_id, key, lease_seconds),
                                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8")
        first_workers.append((worker_id, key, proc))
    pre_results = []
    for worker_id, key, proc in first_workers:
        stdout, stderr = proc.communicate(timeout=15)
        result = json.loads(stdout)
        if proc.returncode != 0 or not result.get("completed") or not result.get("success"):
            raise RuntimeError(f"precheck worker failed: {worker_id}")
        pre_results.append({"worker_id": worker_id, "task_key": key, "pid": proc.pid,
                            "return_code": proc.returncode, "result": result})

    marker = evidence_dir / f"{mode}-{run_id}-external-commit.marker.json"
    crashed = _crash_after_external_response(db_path, run_id, f"{mode}-worker-a", "reserve",
                                              lease_seconds, marker)
    current = store.get_run(run_id)
    reserve_task = next(task for task in current["tasks"] if task["task_key"] == "reserve")
    time.sleep(max(0.0, reserve_task["lease_until"] - time.time()) + 0.08)
    takeover = _run_worker(db_path, run_id, f"{mode}-worker-b", "reserve", lease_seconds)
    verify = _run_worker(db_path, run_id, f"{mode}-verify", "inventory_after", lease_seconds)
    if (not takeover["result"].get("completed") or not takeover["result"].get("success")
            or not verify["result"].get("completed") or not verify["result"].get("success")):
        raise RuntimeError(f"worker takeover or verification failed for {mode}")

    snapshot = store.get_run(run_id)
    inventory = next(task for task in snapshot["tasks"] if task["task_key"] == "inventory_after")["result"]
    booked = inventory["body"].get("reserved")
    package = ROOT / "fixtures" / ("replay-reservation-fault.json" if mode == "faulty" else "replay-reservation-normal.json")
    fixed_sample = run_replay(package, f"{base_url}/{mode}", replay_root)
    fixed_sample["target"] = "fixed_fixture_contract_not_current_run"
    fixed_sample["fixture_source_run_id"] = json.loads(package.read_text(encoding="utf-8"))["source_run_id"]
    actual_evidence = check_actual_run(snapshot, f"{base_url}/{mode}")
    checks = {"fixed_sample_replay": fixed_sample, "actual_run_evidence": actual_evidence}
    statuses = [fixed_sample["qa_status"], actual_evidence["qa_status"]]
    aggregate = ("PASS" if statuses == ["PASS", "PASS"] else
                 "ERROR" if "ERROR" in statuses else
                 "UNKNOWN" if "UNKNOWN" in statuses else "FAIL")
    qa = {"run_id": run_id, "contract_version": "combined-replay-and-actual-run-v1",
          "qa_status": aggregate, "checks": checks}
    store.record_qa(run_id, "combined-replay-and-actual-run-v1", aggregate, qa)
    final = store.get_run(run_id)
    return {"mode": mode, "run_id": run_id, "booked": booked, "worker_a_killed": crashed,
            "takeover": takeover, "verify": verify, "precheck_workers": pre_results,
            "attempts": final["attempts"], "effects": final["effects"], "workers": final["workers"],
            "audit_events": final["audit_events"], "qa": qa, "run_status": final["status"],
            "expectation_met": (booked == 1 and fixed_sample["qa_status"] == "PASS"
                                and actual_evidence["qa_status"] == "PASS" and aggregate == "PASS"
                                and final["status"] == "SUCCEEDED")
                               if mode == "normal" else
                               (booked == 2 and fixed_sample["qa_status"] == "FAIL"
                                and actual_evidence["qa_status"] == "FAIL" and aggregate == "FAIL"
                                and final["status"] == "BLOCKED")}


def run_demo_pair(db_path: str | Path, evidence_dir: str | Path,
                  replay_root: str | Path = DEFAULT_REPLAY_ROOT, lease_seconds: float = 0.8) -> dict:
    database, evidence, replay_root = Path(db_path).resolve(), Path(evidence_dir).resolve(), Path(replay_root).resolve()
    if not 0.2 <= lease_seconds <= 30:
        raise ValueError("lease duration must be 0.2 through 30 seconds")
    evidence.mkdir(parents=True, exist_ok=True)
    service, base_url = _start_replay_service(replay_root)
    try:
        with Store(database) as store:
            cases = [_run_case(store, database, base_url, replay_root, evidence, mode, lease_seconds)
                     for mode in ("normal", "faulty")]
        result = {"contract_version": "agent-reliability-demo-v1", "synthetic_service": base_url,
                  "replay_root": str(replay_root), "cases": cases,
                  "all_expectations_met": all(case["expectation_met"] for case in cases)}
        path = evidence / "demo-result.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result
    finally:
        service.terminate()
        try:
            service.wait(timeout=5)
        except subprocess.TimeoutExpired:
            service.kill()
            service.wait(timeout=5)
