"""Invoke the frozen Replay CLI as an isolated, versioned subprocess."""
from __future__ import annotations

import json
import hashlib
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


def _verify_replay_source(package: Path, root: Path) -> bool:
    manifest_path = package.parent / "source-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("source_hash_rule") != "text CRLF to LF only; fixture SHA-256 raw bytes":
        return False
    keys = {"replay-reservation-fault.json": "fault", "replay-reservation-normal.json": "normal"}
    if package.name not in keys or set(manifest["candidate_fixtures"]) != {"fault", "normal"}:
        return False
    if hashlib.sha256(package.read_bytes()).hexdigest() != manifest["candidate_fixtures"][keys[package.name]]:
        return False
    entries = manifest["frozen_python_source"]
    actual = {p.relative_to(root).as_posix() for p in (root / "src/agent_test_replay").glob("*.py") if p.is_file()}
    if type(entries) is not list or len(entries) != 33 or len(actual) != 33:
        return False
    paths = [item["path"] for item in entries]
    if len(set(paths)) != 33 or set(paths) != actual:
        return False
    for item in entries:
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            return False
        source = root / relative
        # Git may check text files out with CRLF on Windows; the public manifest
        # pins the canonical LF blob contents, without normalizing other bytes.
        normalized = source.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(normalized).hexdigest() != item["sha256"]:
            return False
        blob = hashlib.sha1(b"blob " + str(len(normalized)).encode("ascii") + b"\0" + normalized).hexdigest()
        if blob != item["git_blob_sha1"]:
            return False
    return True


def _validate_local_base_url(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.port is None or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Replay target must be an explicit local HTTP URL")
    return value.rstrip("/")


def run_replay(package_path: str | Path, base_url: str, replay_root: str | Path,
               timeout_seconds: float = 20.0) -> dict:
    package = Path(package_path).resolve()
    root = Path(replay_root).resolve()
    if not package.is_file() or not (root / "src" / "agent_test_replay" / "http_cli.py").is_file():
        return {"qa_status": "ERROR", "error_code": "replay_dependency_missing", "return_code": None}
    try:
        if not _verify_replay_source(package, root):
            return {"qa_status": "ERROR", "error_code": "replay_dependency_hash_mismatch", "return_code": None}
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return {"qa_status": "ERROR", "error_code": "replay_source_manifest_invalid", "return_code": None}
    if not 0.1 <= timeout_seconds <= 60:
        raise ValueError("Replay timeout must be between 0.1 and 60 seconds")
    local_url = _validate_local_base_url(base_url)
    command = [sys.executable, "-m", "agent_test_replay.http_cli", "replay",
               str(package), "--base-url", local_url]
    env = dict(**__import__("os").environ)
    env["PYTHONPATH"] = str(root / "src")
    started = time.perf_counter()
    try:
        completed = subprocess.run(command, cwd=root, env=env, capture_output=True,
                                   text=True, encoding="utf-8", timeout=timeout_seconds, check=False)
    except subprocess.TimeoutExpired:
        return {"qa_status": "ERROR", "error_code": "replay_timeout", "return_code": None,
                "elapsed_seconds": round(time.perf_counter() - started, 6)}
    except OSError as exc:
        return {"qa_status": "ERROR", "error_code": f"replay_spawn_{type(exc).__name__}", "return_code": None,
                "elapsed_seconds": round(time.perf_counter() - started, 6)}
    elapsed = round(time.perf_counter() - started, 6)
    try:
        result = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError):
        return {"qa_status": "ERROR", "error_code": "replay_invalid_json", "return_code": completed.returncode,
                "elapsed_seconds": elapsed}
    if type(result) is not dict or type(result.get("replay_matches")) is not bool:
        return {"qa_status": "ERROR", "error_code": "replay_contract_invalid", "return_code": completed.returncode,
                "elapsed_seconds": elapsed}
    if completed.returncode != 0 or not result["replay_matches"]:
        status = "UNKNOWN"
    elif result.get("status") == "PASSED":
        status = "PASS"
    elif result.get("status") == "VIOLATION":
        status = "FAIL"
    else:
        status = "UNKNOWN"
    run = result.get("run") if type(result.get("run")) is dict else {}
    return {"qa_status": status, "replay_status": result.get("status"),
            "replay_matches": result["replay_matches"], "fingerprint": run.get("fingerprint", []),
            "violations": run.get("violations", []), "return_code": completed.returncode,
            "elapsed_seconds": elapsed}
