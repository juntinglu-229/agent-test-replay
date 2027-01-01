"""Loopback-only P3 workbench for validated synthetic reservation scenarios."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .p3_config import canonical_scenario, scenario_sha256, validate_scenario, strict_json_loads
from .p3_runner import run_configured_case

REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{16,80}$")
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
class QueueConflict(Exception):
    pass


class QueueFull(Exception):
    pass


class JobQueue:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "queue.sqlite3"
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.lockfile = (self.root / "queue.lock").open("a+b")
        self.lockfile.seek(0, 2)
        if self.lockfile.tell() == 0:
            self.lockfile.write(b"0")
            self.lockfile.flush()
        self.lockfile.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lockfile.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            self.lockfile.close()
            raise RuntimeError("queue already owned by another local P3 workbench")
        try:
            with self.connect() as db:
                self.check_namespace(db)
                db.commit()
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,scenario_json TEXT NOT NULL,scenario_sha256 TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,error_code TEXT)")
                db.execute("UPDATE job SET state='INTERRUPTED',error_code='server_interrupted',updated=? WHERE state='RUNNING'", (time.time(),))
        except Exception:
            self.lockfile.close()
            raise
        self.thread = threading.Thread(target=self.loop, name="p3-case-queue", daemon=True)
        self.thread.start()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # Trusted local adapter hooks. Default behavior remains the fixed P4 reservation.
    def check_namespace(self, db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='registered_namespace'").fetchone():
            raise RuntimeError("data directory belongs to the registered-target panel")

    def validate_config(self, value):
        return validate_scenario(value)

    def config_digest(self, scenario):
        return scenario_sha256(scenario)

    def canonical_config(self, scenario):
        return canonical_scenario(scenario).decode("utf-8")

    def run_case(self, output, scenario):
        return run_configured_case(output / "workflow.sqlite3", output, scenario, lease_seconds=0.8)

    def result_digest(self, result):
        return result["scenario_sha256"]

    def result_summary(self, result):
        return {"run_id": result["run_id"], "run_status": result["run_status"],
                "booked": result["booked"], "qa_status": result["qa"]["qa_status"],
                "tasks": [{"task_key": task["task_key"], "status": task["status"],
                           "attempt_count": task["attempt_count"], "fence": task["fence"]}
                          for task in result["tasks"]]}

    def finish_job(self, db, row, result, state, error):
        db.execute("UPDATE job SET state=?,error_code=?,updated=? WHERE id=?",
                   (state, error, time.time(), row["id"]))

    def submission_response(self, job, created):
        return {"id": job["id"], "state": job["state"], "created": created,
                "scenario_sha256": job["scenario_sha256"]}

    def read_result(self, job_id):
        path = self.root / job_id / "result.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def create(self, scenario_value: object, request_id: str):
        scenario = self.validate_config(scenario_value)
        if type(request_id) is not str or not REQUEST_ID.fullmatch(request_id):
            raise ValueError("request_id_invalid")
        digest = self.config_digest(scenario)
        serialized = self.canonical_config(scenario)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM job WHERE request_id=?", (request_id,)).fetchone()
            if existing:
                if existing["scenario_sha256"] != digest:
                    raise QueueConflict()
                return dict(existing), False
            if db.execute("SELECT count(*) FROM job WHERE state IN ('QUEUED','RUNNING')").fetchone()[0] >= 8:
                raise QueueFull()
            now, job_id = time.time(), uuid.uuid4().hex
            db.execute("INSERT INTO job VALUES(?,?,?,?,?,?,?,NULL)",
                       (job_id, request_id, serialized, digest, "QUEUED", now, now))
            row = db.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()
        self.wake.set()
        return dict(row), True

    def list(self):
        with self.connect() as db:
            rows = db.execute("SELECT id,request_id,scenario_json,scenario_sha256,state,created,updated,error_code FROM job ORDER BY created DESC LIMIT 50").fetchall()
        return [self._public(dict(row)) for row in rows]

    @staticmethod
    def _public(row: dict) -> dict:
        row["scenario"] = json.loads(row.pop("scenario_json"))
        return row

    def get(self, job_id: str):
        if not JOB_ID.fullmatch(job_id):
            return None
        with self.connect() as db:
            row = db.execute("SELECT id,request_id,scenario_json,scenario_sha256,state,created,updated,error_code FROM job WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return None
        job = self._public(dict(row))
        result = self.read_result(job_id)
        job["evidence_available"] = result is not None
        if result is not None:
            job.update(self.result_summary(result))
        return job

    def evidence(self, job_id: str):
        if not JOB_ID.fullmatch(job_id):
            return None
        return self.read_result(job_id)

    def loop(self):
        while not self.stop.is_set():
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM job WHERE state='QUEUED' ORDER BY created,id LIMIT 1").fetchone()
                if row:
                    db.execute("UPDATE job SET state='RUNNING',updated=? WHERE id=?", (time.time(), row["id"]))
            if row is None:
                self.wake.wait(0.2)
                self.wake.clear()
                continue
            job_id = row["id"]
            output = self.root / job_id
            result = None
            try:
                scenario = self.validate_config(json.loads(row["scenario_json"]))
                if self.config_digest(scenario) != row["scenario_sha256"]:
                    raise RuntimeError("scenario_hash_changed_before_execution")
                result = self.run_case(output, scenario)
                if self.result_digest(result) != row["scenario_sha256"]:
                    raise RuntimeError("scenario_hash_changed_before_execution")
                status = result["qa"]["qa_status"]
                state = "SUCCEEDED" if status == "PASS" else "BLOCKED" if status in {"FAIL", "UNKNOWN"} else "ERROR"
                error = None if state in {"SUCCEEDED", "BLOCKED"} else "qa_error"
            except Exception as exc:
                state, error = "ERROR", "execution_failed"
                if output.is_dir():
                    (output / "error.json").write_text(json.dumps({"error_code": error,
                                                                    "exception_type": type(exc).__name__}) + "\n",
                                                            encoding="utf-8")
            with self.connect() as db:
                self.finish_job(db, row, result, state, error)

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(60)
        if self.thread.is_alive():
            raise TimeoutError("P3 queue worker did not stop before shutdown timeout")
        self.lockfile.close()


def create_server(root: Path, port: int = 8892, *, queue_type=JobQueue,
                  page_name="p3_workbench.html", health_mode="p3-configured-synthetic-only", health_extra=None, launcher_proof=None, exclusive_bind=False):
    page = (Path(__file__).parent / page_name).read_bytes()
    queue = queue_type(root)

    class Handler(BaseHTTPRequestHandler):
        def host(self):
            values = self.headers.get_all("Host", [])
            if len(values) != 1:
                return None
            value = values[0].lower().strip()
            match = re.fullmatch(r"(?:localhost|127\.0\.0\.1):([0-9]{1,5})", value)
            if not match or not 1 <= int(match.group(1)) <= 65535:
                return None
            allowed = {f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"}
            return value if value in allowed else None

        def send(self, status: int, payload, content_type="application/json; charset=utf-8", attachment_name=None):
            raw = payload if type(payload) is bytes else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header("X-Frame-Options", "DENY")
            if attachment_name is not None:
                if not re.fullmatch(r"registered-evidence-[0-9a-f]{32}\.json", attachment_name):
                    raise ValueError("invalid attachment name")
                self.send_header("Content-Disposition", f'attachment; filename="{attachment_name}"')
            self.end_headers()
            self.wfile.write(raw)

        def reject(self, status: int, code: str):
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) == 1 and re.fullmatch(r"[0-9]{1,4}", lengths[0]) and 0 < int(lengths[0]) <= 4096 and not self.headers.get("Transfer-Encoding"):
                try:
                    self.connection.settimeout(2)
                    self.rfile.read(int(lengths[0]))
                except OSError:
                    pass
            self.send(status, {"error": code})

        def do_GET(self):
            if not self.host():
                return self.send(403, {"error": "host_not_allowed"})
            path = urlsplit(self.path).path
            if path == "/":
                return self.send(200, page, "text/html; charset=utf-8")
            if path == "/health":
                return self.send(200, {"status": "ok", "mode": health_mode, **(health_extra or {})})
            proof = re.fullmatch(r"/launcher-proof/([0-9a-f]{64})", self.path)
            if proof and launcher_proof is not None:
                origins = self.headers.get_all("Origin", [])
                if (origins not in ([], [f"http://{self.host()}"])
                        or self.headers.get("Sec-Fetch-Site", "") not in {"", "same-origin", "none"}):
                    return self.send(403, {"error": "origin_not_allowed"})
                return self.send(200, launcher_proof(proof.group(1)))
            if path == "/api/jobs":
                return self.send(200, {"jobs": queue.list()})
            export = re.fullmatch(r"/api/jobs/([0-9a-f]{32})/export", self.path)
            if export and hasattr(queue, "export_bundle"):
                host = self.host()
                origins = self.headers.get_all("Origin", [])
                if (origins not in ([], [f"http://{host}"])
                        or self.headers.get("Sec-Fetch-Site", "") not in {"", "same-origin", "none"}):
                    return self.send(403, {"error": "origin_not_allowed"})
                data = queue.export_bundle(export.group(1))
                if data is None:
                    return self.send(404, {"error": "validated_export_unavailable"})
                return self.send(200, data, attachment_name=f"registered-evidence-{export.group(1)}.json")
            match = re.fullmatch(r"/api/jobs/([0-9a-f]{32})(/evidence)?", path)
            if match:
                result = queue.evidence(match.group(1)) if match.group(2) else queue.get(match.group(1))
                return self.send(200, result) if result else self.send(404, {"error": "not_found"})
            return self.send(404, {"error": "not_found"})

        def do_POST(self):
            host = self.host()
            if not host:
                return self.reject(403, "host_not_allowed")
            if self.headers.get_all("Origin", []) != [f"http://{host}"] or self.headers.get("Sec-Fetch-Site", "") not in {"", "same-origin"}:
                return self.reject(403, "origin_not_allowed")
            if self.path != "/api/jobs":
                return self.reject(404, "not_found")
            if self.headers.get_all("Content-Type", []) != ["application/json"] or self.headers.get("Transfer-Encoding"):
                return self.reject(415, "json_required")
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0]) or not 1 <= int(lengths[0]) <= 4096:
                return self.reject(400, "invalid_length")
            try:
                self.connection.settimeout(2)
                raw = self.rfile.read(int(lengths[0]))
                if len(raw) != int(lengths[0]):
                    raise ValueError("request_body_incomplete")
                payload = strict_json_loads(raw)
                if type(payload) is not dict or set(payload) != {"request_id", "scenario"}:
                    raise ValueError("request_fields_invalid")
                job, created = queue.create(payload["scenario"], payload["request_id"])
                return self.send(201 if created else 200, queue.submission_response(job, created))
            except QueueConflict:
                return self.send(409, {"error": "request_id_conflict"})
            except QueueFull:
                return self.send(429, {"error": "queue_full"})
            except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
                code = str(exc) if str(exc).startswith("scenario_") or str(exc).startswith("request_") else "invalid_scenario"
                return self.send(400, {"error": code})
            except OSError:
                return self.send(400, {"error": "request_timeout"})

        def do_OPTIONS(self):
            return self.send(405, {"error": "method_not_allowed"})

        def log_message(self, *args):
            return None

    class Server(ThreadingHTTPServer):
        request_queue_size = 32
        def server_bind(self):
            if exclusive_bind and os.name == "nt":
                self.allow_reuse_address = False
                self.allow_reuse_port = False
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    try:
        server = Server(("127.0.0.1", port), Handler)
        server.jobs = queue
        return server
    except Exception:
        queue.close()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8892)
    parser.add_argument("--data", type=Path, default=Path("data/p3-workbench"))
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    server = create_server(args.data, args.port)
    print(f"P3 configured synthetic workbench http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        server.jobs.close()


if __name__ == "__main__":
    main()
