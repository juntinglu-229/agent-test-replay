"""SQLite durability and state transitions for the local reliability POC."""
from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta(version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS workflow(
  workflow_id TEXT NOT NULL, version TEXT NOT NULL, definition_json TEXT NOT NULL,
  created_at REAL NOT NULL, PRIMARY KEY(workflow_id, version));
CREATE TABLE IF NOT EXISTS run(
  run_id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, workflow_version TEXT NOT NULL,
  status TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  FOREIGN KEY(workflow_id, workflow_version) REFERENCES workflow(workflow_id, version));
CREATE TABLE IF NOT EXISTS task(
  task_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, task_key TEXT NOT NULL, kind TEXT NOT NULL,
  depends_on_json TEXT NOT NULL, input_json TEXT NOT NULL, status TEXT NOT NULL,
  attempt_count INTEGER NOT NULL DEFAULT 0, lease_owner TEXT, lease_until REAL,
  fence INTEGER NOT NULL DEFAULT 0, result_json TEXT, error_json TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL,
  UNIQUE(run_id, task_key), FOREIGN KEY(run_id) REFERENCES run(run_id));
CREATE TABLE IF NOT EXISTS worker(
  worker_id TEXT PRIMARY KEY, status TEXT NOT NULL, last_seen_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS attempt(
  attempt_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, attempt_no INTEGER NOT NULL,
  worker_id TEXT NOT NULL, fence INTEGER NOT NULL, status TEXT NOT NULL,
  started_at REAL NOT NULL, ended_at REAL, result_json TEXT, error_json TEXT,
  UNIQUE(task_id, attempt_no), FOREIGN KEY(task_id) REFERENCES task(task_id));
CREATE TABLE IF NOT EXISTS effect(
  effect_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, task_id TEXT NOT NULL,
  idempotency_key TEXT NOT NULL, state TEXT NOT NULL, request_json TEXT NOT NULL,
  result_json TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  UNIQUE(run_id, task_id, idempotency_key), FOREIGN KEY(task_id) REFERENCES task(task_id));
CREATE TABLE IF NOT EXISTS audit_event(
  event_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, task_id TEXT, worker_id TEXT,
  event_type TEXT NOT NULL, detail_json TEXT NOT NULL, created_at REAL NOT NULL,
  FOREIGN KEY(run_id) REFERENCES run(run_id));
CREATE TABLE IF NOT EXISTS qa_result(
  qa_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, contract_version TEXT NOT NULL,
  status TEXT NOT NULL, result_json TEXT NOT NULL, created_at REAL NOT NULL,
  FOREIGN KEY(run_id) REFERENCES run(run_id));
CREATE INDEX IF NOT EXISTS task_ready_idx ON task(run_id,status,lease_until);
CREATE INDEX IF NOT EXISTS audit_run_idx ON audit_event(run_id,created_at);
"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _validate_dag(specs):
    if not isinstance(specs, list) or not specs:
        raise ValueError("tasks must be a non-empty list")
    required = {"task_key", "kind", "depends_on", "input"}
    by_key = {}
    for spec in specs:
        if type(spec) is not dict or set(spec) != required:
            raise ValueError("invalid task fields")
        key, kind, deps, inputs = (spec["task_key"], spec["kind"], spec["depends_on"], spec["input"])
        if not isinstance(key, str) or not key or len(key) > 80 or key in by_key:
            raise ValueError("task keys must be unique non-empty strings")
        if not isinstance(kind, str) or not kind or type(deps) is not list or type(inputs) is not dict:
            raise ValueError("invalid task values")
        if any(not isinstance(dep, str) or dep == key for dep in deps) or len(deps) != len(set(deps)):
            raise ValueError("invalid task dependencies")
        by_key[key] = spec
    for spec in specs:
        if not set(spec["depends_on"]) <= set(by_key):
            raise ValueError("unknown task dependency")
    visiting, visited = set(), set()
    def visit(key):
        if key in visiting:
            raise ValueError("task dependency cycle")
        if key in visited:
            return
        visiting.add(key)
        for dep in by_key[key]["depends_on"]:
            visit(dep)
        visiting.remove(key)
        visited.add(key)
    for key in by_key:
        visit(key)
    return by_key


QA_CONTRACT = "combined-replay-and-actual-run-v1"
_QA_ACTUAL_CHECKS = {"run_trace_fence_effect_bound", "live_inventory_http_200", "live_reservation_http_200",
                     "reservation_matches_current_run", "inventory_arithmetic_valid", "capacity_not_exceeded"}


def _validate_pass_evidence(db, run_id: str, contract_version: str, result: dict) -> bool:
    """Verify the versioned combined evidence and its durable run binding.

    This is a local POC contract, not authenticated remote attestation.
    """
    try:
        if (contract_version != QA_CONTRACT or set(result) != {"run_id", "contract_version", "qa_status", "checks"}
                or result["contract_version"] != QA_CONTRACT or result["qa_status"] != "PASS"):
            return False
        checks = result["checks"]
        if type(checks) is not dict or set(checks) != {"fixed_sample_replay", "actual_run_evidence"}:
            return False
        fixed, actual = checks["fixed_sample_replay"], checks["actual_run_evidence"]
        if (type(fixed) is not dict or type(actual) is not dict or fixed.get("qa_status") != "PASS"
                or fixed.get("replay_status") != "PASSED" or fixed.get("replay_matches") is not True
                or type(fixed.get("return_code")) is not int or fixed["return_code"] != 0
                or type(fixed.get("elapsed_seconds")) not in (int, float)
                or not math.isfinite(fixed["elapsed_seconds"]) or fixed["elapsed_seconds"] < 0
                or fixed.get("fingerprint") != [] or fixed.get("violations") != []
                or fixed.get("target") != "fixed_fixture_contract_not_current_run"
                or fixed.get("fixture_source_run_id") != "agent-reliability-normal-control-v1"
                or actual.get("qa_status") != "PASS" or actual.get("run_id") != run_id
                or actual.get("contract_version") != "actual-run-evidence-v1"
                or actual.get("target") != "current_run_live_synthetic_state"):
            return False
        actual_checks = actual["checks"]
        if type(actual_checks) is not dict or set(actual_checks) != _QA_ACTUAL_CHECKS or any(v is not True for v in actual_checks.values()):
            return False
        obs = actual["observed"]
        if type(obs) is not dict or set(obs) != {"scope", "tool_call_id", "reservation_id", "reservation", "inventory", "attempt_fences", "effect_count_for_reserve"}:
            return False
        tasks = {row["task_key"]: row for row in db.execute("SELECT * FROM task WHERE run_id=?", (run_id,))}
        if set(tasks) != {"policy", "inventory_before", "reserve", "inventory_after"}:
            return False
        reserve, after, before, policy = (tasks[k] for k in ("reserve", "inventory_after", "inventory_before", "policy"))
        ri, ai, bi = (json.loads(row["input_json"]) for row in (reserve, after, before))
        rr, ar, br, pr = (json.loads(row["result_json"]) for row in (reserve, after, before, policy))
        scope, call_id, quantity, sku = ri["scope"], ri["tool_call_id"], ri["quantity"], ri["sku"]
        reservation, inventory = obs["reservation"], obs["inventory"]
        if (not isinstance(scope, str) or not scope or ri["idempotency_key"] != call_id
                or not (scope == ai["scope"] == bi["scope"] == obs["scope"])
                or call_id != f"reserve-{scope}" or ai["tool_call_id"] != f"inventory-after-{scope}"
                or bi["tool_call_id"] != f"inventory-before-{scope}" or obs["tool_call_id"] != call_id
                or pr.get("allowed") is not True or type(quantity) is not int or quantity <= 0
                or type(pr.get("quantity")) is not int or pr["quantity"] != quantity
                or type(pr.get("capacity")) is not int or not quantity <= pr["capacity"]
                or type(rr["http_status"]) is not int or not 200 <= rr["http_status"] < 300
                or type(ar["http_status"]) is not int or ar["http_status"] != 200
                or type(br["http_status"]) is not int or br["http_status"] != 200
                or obs["reservation_id"] != rr["body"]["id"] or reservation["id"] != obs["reservation_id"]
                or reservation["tool_call_id"] != call_id or reservation["status"] != "held"
                or type(reservation["quantity"]) is not int or reservation["quantity"] != quantity
                or type(rr["body"]["quantity"]) is not int or rr["body"]["quantity"] != quantity
                or reservation["sku"] != sku or rr["body"]["sku"] != sku
                or _json(inventory) != _json(ar["body"])
                or inventory["sku"] != sku or type(inventory["reserved"]) is not int
                or type(inventory["capacity"]) is not int or type(inventory["available"]) is not int
                or not 0 <= inventory["reserved"] <= inventory["capacity"]
                or inventory["available"] != inventory["capacity"] - inventory["reserved"]
                or type(obs["attempt_fences"]) is not list or len(obs["attempt_fences"]) != 2
                or any(type(value) is not int for value in obs["attempt_fences"])
                or obs["attempt_fences"] != [1,2] or type(obs["effect_count_for_reserve"]) is not int
                or obs["effect_count_for_reserve"] != 1):
            return False
        attempts = db.execute("SELECT * FROM attempt WHERE task_id=? ORDER BY attempt_no", (reserve["task_id"],)).fetchall()
        effects = db.execute("SELECT * FROM effect WHERE run_id=? AND task_id=?", (run_id, reserve["task_id"])).fetchall()
        return (len(attempts) == 2 and [row["fence"] for row in attempts] == [1,2]
                and [row["status"] for row in attempts] == ["LEASE_EXPIRED", "SUCCEEDED"]
                and _json(json.loads(attempts[1]["result_json"])) == _json(rr) and len(effects) == 1
                and effects[0]["state"] == "COMMITTED" and effects[0]["idempotency_key"] == call_id
                and _json(json.loads(effects[0]["request_json"])) == _json({"mode": ri["mode"], "sku": sku, "quantity": quantity})
                and _json(json.loads(effects[0]["result_json"])) == _json(rr))
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return False


def _validate_p3_pass_evidence(db, run_id: str, contract_version: str, result: dict) -> bool:
    """Validate configured current-run evidence, never the P2 fixed fixture contract."""
    try:
        from .p3_config import scenario_sha256, validate_scenario
        if contract_version != "p3-configured-current-run-v1" or type(result) is not dict:
            return False
        if set(result) != {"run_id", "scenario_sha256", "scenario", "contract_version", "qa_status", "checks"}:
            return False
        config = validate_scenario(result["scenario"]); digest = scenario_sha256(config)
        if (result["run_id"] != run_id or result["scenario_sha256"] != digest
                or result["contract_version"] != contract_version or result["qa_status"] != "PASS"):
            return False
        checks = result["checks"]
        if type(checks) is not dict or set(checks) != {"actual_run_evidence"}:return False
        actual = checks["actual_run_evidence"]
        if (type(actual) is not dict or actual.get("qa_status") != "PASS" or actual.get("run_id") != run_id
                or actual.get("contract_version") != "actual-run-evidence-v1" or actual.get("target") != "current_run_live_synthetic_state"
                or actual.get("scenario_binding_verified") is not True or actual.get("scenario_sha256") != digest):return False
        actual_checks=actual.get("checks")
        if type(actual_checks) is not dict or set(actual_checks)!=_QA_ACTUAL_CHECKS or any(v is not True for v in actual_checks.values()):return False
        obs=actual["observed"]
        if type(obs) is not dict or set(obs)!={"scope","tool_call_id","reservation_id","reservation","inventory","attempt_fences","effect_count_for_reserve"}:return False
        if (type(obs["attempt_fences"]) is not list or len(obs["attempt_fences"])!=2 or any(type(x) is not int for x in obs["attempt_fences"])
                or obs["attempt_fences"]!=[1,2] or type(obs["effect_count_for_reserve"]) is not int or obs["effect_count_for_reserve"]!=1):return False
        rows={row["task_key"]:row for row in db.execute("SELECT * FROM task WHERE run_id=?",(run_id,))}
        if set(rows)!={"policy","inventory_before","reserve","inventory_after"}:return False
        inputs={k:json.loads(row["input_json"]) for k,row in rows.items()};results={k:json.loads(row["result_json"]) for k,row in rows.items()}
        if any(i.get("scenario_sha256")!=digest or i.get("scenario_name")!=config["name"] for i in inputs.values()):return False
        pi,bi,ri,ai=(inputs[k] for k in ("policy","inventory_before","reserve","inventory_after"));pr,br,rr,ar=(results[k] for k in ("policy","inventory_before","reserve","inventory_after"))
        capacity,quantity,mode=config["capacity"],config["quantity"],config["mode"];scope=ri["scope"];sku=ri["sku"];call=ri["tool_call_id"]
        if (type(pi.get("capacity")) is not int or pi["capacity"]!=capacity or type(pi.get("quantity")) is not int or pi["quantity"]!=quantity
                or type(ri.get("quantity")) is not int or ri["quantity"]!=quantity or not isinstance(scope,str) or not scope or sku!="synthetic-slot"
                or not (ri["mode"]==bi["mode"]==ai["mode"]==mode) or not (ri["base_url"]==bi["base_url"]==ai["base_url"])
                or not (scope==bi["scope"]==ai["scope"]==obs["scope"]) or not (call==ri["idempotency_key"]==obs["tool_call_id"]==f"reserve-{scope}")
                or bi["tool_call_id"]!=f"inventory-before-{scope}" or ai["tool_call_id"]!=f"inventory-after-{scope}" or bi["sku"]!=sku or ai["sku"]!=sku
                or not isinstance(pi["rule_version"],str) or not pi["rule_version"]
                or _json(pr)!=_json({"allowed":True,"capacity":capacity,"quantity":quantity,"rule_version":pi["rule_version"]})):return False
        inventory={"sku":sku,"capacity":capacity,"reserved":quantity,"available":capacity-quantity}
        if (_json(br)!=_json({"http_status":200,"body":{"sku":sku,"capacity":capacity,"reserved":0,"available":capacity}})
                or _json(ar)!=_json({"http_status":200,"body":inventory}) or _json(obs["inventory"])!=_json(inventory)):return False
        rid=obs["reservation_id"]
        if not isinstance(rid,str) or not rid:return False
        if (_json(rr)!=_json({"http_status":200,"body":{"id":rid,"sku":sku,"quantity":quantity,"reused":True}})
                or _json(obs["reservation"])!=_json({"id":rid,"sku":sku,"quantity":quantity,"status":"held","tool_call_id":call})):return False
        effects=db.execute("SELECT * FROM effect WHERE run_id=? AND task_id=?",(run_id,rows["reserve"]["task_id"])).fetchall()
        if (len(effects)!=1 or effects[0]["state"]!="COMMITTED" or effects[0]["idempotency_key"]!=call
                or _json(json.loads(effects[0]["request_json"]))!=_json({"mode":mode,"sku":sku,"quantity":quantity})
                or _json(json.loads(effects[0]["result_json"]))!=_json(rr)):return False
        for key,row in rows.items():
            count=2 if key=="reserve" else 1;attempts=db.execute("SELECT * FROM attempt WHERE task_id=? ORDER BY attempt_no",(row["task_id"],)).fetchall()
            if (len(attempts)!=count or row["fence"]!=count or row["attempt_count"]!=count or [a["fence"] for a in attempts]!=list(range(1,count+1))
                    or [a["attempt_no"] for a in attempts]!=list(range(1,count+1)) or [a["status"] for a in attempts]!=["LEASE_EXPIRED"]*(count-1)+["SUCCEEDED"]
                    or any(a["result_json"] is not None for a in attempts[:-1]) or _json(json.loads(attempts[-1]["result_json"]))!=_json(results[key])):return False
        return True
    except (ImportError,KeyError,TypeError,ValueError,IndexError,AttributeError):return False


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
            row = db.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
            if row is None:
                db.execute("INSERT INTO schema_meta(version) VALUES (?)", (SCHEMA_VERSION,))
            elif row[0] != SCHEMA_VERSION:
                raise ValueError("unsupported POC database schema version")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        try:
            yield db
        finally:
            db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def create_run(self, workflow_id: str, workflow_version: str, task_specs: list[dict]) -> str:
        if not isinstance(workflow_id, str) or not workflow_id or not isinstance(workflow_version, str) or not workflow_version:
            raise ValueError("workflow ID and version are required")
        by_key = _validate_dag(task_specs)
        now, run_id = time.time(), str(uuid4())
        definition = {"workflow_id": workflow_id, "version": workflow_version,
                      "tasks": [{"task_key": spec["task_key"], "kind": spec["kind"],
                                 "depends_on": spec["depends_on"]} for spec in by_key.values()]}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO workflow VALUES (?,?,?,?)",
                       (workflow_id, workflow_version, _json(definition), now))
            existing = db.execute("SELECT definition_json FROM workflow WHERE workflow_id=? AND version=?",
                                  (workflow_id, workflow_version)).fetchone()
            if existing[0] != _json(definition):
                db.rollback()
                raise ValueError("workflow version already exists with a different definition")
            db.execute("INSERT INTO run VALUES (?,?,?,?,?,?)", (run_id, workflow_id, workflow_version, "PENDING", now, now))
            for spec in by_key.values():
                db.execute("INSERT INTO task(task_id,run_id,task_key,kind,depends_on_json,input_json,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                           (str(uuid4()), run_id, spec["task_key"], spec["kind"], _json(spec["depends_on"]), _json(spec["input"]), "PENDING", now, now))
            db.commit()
        return run_id

    def get_run(self, run_id: str) -> dict:
        with self._connect() as db:
            run = db.execute("SELECT * FROM run WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                raise KeyError("unknown run")
            tasks = db.execute("SELECT * FROM task WHERE run_id=? ORDER BY created_at,task_key", (run_id,)).fetchall()
            qa = db.execute("SELECT * FROM qa_result WHERE run_id=? ORDER BY created_at", (run_id,)).fetchall()
            audit = db.execute("SELECT * FROM audit_event WHERE run_id=? ORDER BY created_at,event_id", (run_id,)).fetchall()
            attempts = db.execute("SELECT a.* FROM attempt a JOIN task t ON t.task_id=a.task_id WHERE t.run_id=? ORDER BY a.started_at,a.attempt_no", (run_id,)).fetchall()
            effects = db.execute("SELECT * FROM effect WHERE run_id=? ORDER BY created_at,effect_id", (run_id,)).fetchall()
            workers = db.execute("SELECT DISTINCT w.* FROM worker w JOIN attempt a ON a.worker_id=w.worker_id JOIN task t ON t.task_id=a.task_id WHERE t.run_id=? ORDER BY w.worker_id", (run_id,)).fetchall()
        return {"run_id": run["run_id"], "workflow_id": run["workflow_id"], "workflow_version": run["workflow_version"],
                "status": run["status"], "created_at": run["created_at"], "updated_at": run["updated_at"],
                "tasks": [{**dict(t), "depends_on": json.loads(t["depends_on_json"]), "input": json.loads(t["input_json"]),
                           "result": json.loads(t["result_json"]) if t["result_json"] else None,
                           "error": json.loads(t["error_json"]) if t["error_json"] else None} for t in tasks],
                "qa_results": [{**dict(q), "result": json.loads(q["result_json"])} for q in qa],
                "attempts": [{**dict(a), "result": json.loads(a["result_json"]) if a["result_json"] else None,
                              "error": json.loads(a["error_json"]) if a["error_json"] else None} for a in attempts],
                "workers": [dict(w) for w in workers],
                "effects": [{**dict(e), "request": json.loads(e["request_json"]),
                             "result": json.loads(e["result_json"]) if e["result_json"] else None} for e in effects],
                "audit_events": [{**dict(a), "detail": json.loads(a["detail_json"])} for a in audit]}

    def claim_task(self, worker_id: str, *, run_id: str | None = None,
                   task_key: str | None = None, lease_seconds: float = 5.0) -> dict | None:
        if not isinstance(worker_id, str) or not worker_id or not 0.05 <= lease_seconds <= 3600:
            raise ValueError("invalid worker ID or lease duration")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO worker VALUES (?,?,?) ON CONFLICT(worker_id) DO UPDATE SET status='ACTIVE',last_seen_at=excluded.last_seen_at",
                       (worker_id, "ACTIVE", now))
            clauses = ["(status='PENDING' OR (status='RUNNING' AND lease_until<?))",
                       "EXISTS (SELECT 1 FROM run r WHERE r.run_id=task.run_id AND r.status IN ('PENDING','RUNNING'))"]
            args = [now]
            if run_id is not None:
                clauses.append("run_id=?"); args.append(run_id)
            if task_key is not None:
                clauses.append("task_key=?"); args.append(task_key)
            candidates = db.execute("SELECT * FROM task WHERE " + " AND ".join(clauses) + " ORDER BY created_at,task_key", args).fetchall()
            chosen = None
            for row in candidates:
                deps = json.loads(row["depends_on_json"])
                if not deps:
                    chosen = row
                    break
                done = db.execute("SELECT task_key,status FROM task WHERE run_id=? AND task_key IN ({})".format(",".join("?" for _ in deps)),
                                  (row["run_id"], *deps)).fetchall()
                if len(done) == len(deps) and all(item["status"] == "SUCCEEDED" for item in done):
                    chosen = row
                    break
            if chosen is None:
                db.commit()
                return None
            if chosen["status"] == "RUNNING":
                db.execute("UPDATE attempt SET status='LEASE_EXPIRED',ended_at=? WHERE task_id=? AND status='RUNNING'",
                           (now, chosen["task_id"]))
                db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                           (str(uuid4()), chosen["run_id"], chosen["task_id"], chosen["lease_owner"], "LEASE_EXPIRED",
                            _json({"previous_fence": chosen["fence"], "new_worker": worker_id}), now))
                db.execute("UPDATE worker SET status='LOST',last_seen_at=? WHERE worker_id=? AND worker_id<>?",
                           (now, chosen["lease_owner"], worker_id))
            fence, attempt_no, attempt_id = chosen["fence"] + 1, chosen["attempt_count"] + 1, str(uuid4())
            db.execute("UPDATE task SET status='RUNNING',attempt_count=?,lease_owner=?,lease_until=?,fence=?,updated_at=? WHERE task_id=?",
                       (attempt_no, worker_id, now + lease_seconds, fence, now, chosen["task_id"]))
            db.execute("INSERT INTO attempt VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (attempt_id, chosen["task_id"], attempt_no, worker_id, fence, "RUNNING", now, None, None, None))
            db.execute("UPDATE run SET status='RUNNING',updated_at=? WHERE run_id=?", (now, chosen["run_id"]))
            db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                       (str(uuid4()), chosen["run_id"], chosen["task_id"], worker_id, "TASK_CLAIMED",
                        _json({"fence": fence, "attempt": attempt_no, "lease_seconds": lease_seconds}), now))
            db.commit()
            return {"task_id": chosen["task_id"], "run_id": chosen["run_id"], "task_key": chosen["task_key"],
                    "kind": chosen["kind"], "depends_on": json.loads(chosen["depends_on_json"]),
                    "input": json.loads(chosen["input_json"]), "worker_id": worker_id,
                    "fence": fence, "attempt": attempt_no, "lease_until": now + lease_seconds}

    def heartbeat(self, worker_id: str, task_id: str, fence: int, lease_seconds: float = 5.0) -> bool:
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT run_id,lease_owner,fence,lease_until,status FROM task WHERE task_id=?", (task_id,)).fetchone()
            valid = bool(row and row["status"] == "RUNNING" and row["lease_owner"] == worker_id
                         and row["fence"] == fence and row["lease_until"] >= now)
            if valid:
                db.execute("UPDATE task SET lease_until=?,updated_at=? WHERE task_id=?", (now + lease_seconds, now, task_id))
                db.execute("UPDATE worker SET status='ACTIVE',last_seen_at=? WHERE worker_id=?", (now, worker_id))
            elif row:
                db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                           (str(uuid4()), row["run_id"], task_id, worker_id, "HEARTBEAT_REJECTED",
                            _json({"fence": fence}), now))
            db.commit()
        return valid

    def finish_task(self, worker_id: str, task_id: str, fence: int, result: dict,
                    *, status: str = "SUCCEEDED", error: dict | None = None) -> bool:
        if status not in {"SUCCEEDED", "FAILED"} or type(result) is not dict:
            raise ValueError("invalid task completion")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM task WHERE task_id=?", (task_id,)).fetchone()
            valid = bool(row and row["status"] == "RUNNING" and row["lease_owner"] == worker_id
                         and row["fence"] == fence and row["lease_until"] >= now)
            if not valid:
                if row:
                    db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                               (str(uuid4()), row["run_id"], task_id, worker_id, "STALE_RESULT_REJECTED",
                                _json({"fence": fence, "current_fence": row["fence"]}), now))
                db.commit()
                return False
            db.execute("UPDATE task SET status=?,lease_owner=NULL,lease_until=NULL,result_json=?,error_json=?,updated_at=? WHERE task_id=?",
                       (status, _json(result), _json(error) if error is not None else None, now, task_id))
            db.execute("UPDATE attempt SET status=?,ended_at=?,result_json=?,error_json=? WHERE task_id=? AND worker_id=? AND fence=? AND status='RUNNING'",
                       (status, now, _json(result), _json(error) if error is not None else None, task_id, worker_id, fence))
            db.execute("UPDATE worker SET status='IDLE',last_seen_at=? WHERE worker_id=?", (now, worker_id))
            rows = db.execute("SELECT status FROM task WHERE run_id=?", (row["run_id"],)).fetchall()
            states = [item["status"] for item in rows]
            run_status = ("FAILED" if "FAILED" in states else
                          "QA_PENDING" if states and all(state == "SUCCEEDED" for state in states) else "RUNNING")
            db.execute("UPDATE run SET status=?,updated_at=? WHERE run_id=?", (run_status, now, row["run_id"]))
            db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                       (str(uuid4()), row["run_id"], task_id, worker_id, "TASK_FINISHED",
                        _json({"fence": fence, "status": status}), now))
            db.commit()
        return True

    def prepare_effect(self, worker_id: str, task_id: str, fence: int,
                       idempotency_key: str, request: dict) -> dict:
        if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 160 or type(request) is not dict:
            raise ValueError("invalid effect key or request")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT run_id,lease_owner,fence,lease_until,status FROM task WHERE task_id=?", (task_id,)).fetchone()
            if not task or task["status"] != "RUNNING" or task["lease_owner"] != worker_id or task["fence"] != fence or task["lease_until"] < now:
                db.rollback()
                raise RuntimeError("lease lost before effect prepare")
            row = db.execute("SELECT * FROM effect WHERE run_id=? AND task_id=? AND idempotency_key=?",
                             (task["run_id"], task_id, idempotency_key)).fetchone()
            if row is None:
                effect_id = str(uuid4())
                db.execute("INSERT INTO effect VALUES (?,?,?,?,?,?,?,?,?)",
                           (effect_id, task["run_id"], task_id, idempotency_key, "PREPARED", _json(request), None, now, now))
                db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                           (str(uuid4()), task["run_id"], task_id, worker_id, "EFFECT_PREPARED",
                            _json({"effect_id": effect_id, "idempotency_key": idempotency_key}), now))
                row = db.execute("SELECT * FROM effect WHERE effect_id=?", (effect_id,)).fetchone()
            elif row["request_json"] != _json(request):
                db.rollback()
                raise ValueError("idempotency key reused with different effect request")
            db.commit()
        return {**dict(row), "request": json.loads(row["request_json"]),
                "result": json.loads(row["result_json"]) if row["result_json"] else None}

    def complete_effect(self, worker_id: str, task_id: str, fence: int, effect_id: str, result: dict) -> bool:
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT run_id,lease_owner,fence,lease_until,status FROM task WHERE task_id=?", (task_id,)).fetchone()
            effect = db.execute("SELECT * FROM effect WHERE effect_id=? AND task_id=?", (effect_id, task_id)).fetchone()
            valid = bool(task and effect and task["status"] == "RUNNING" and task["lease_owner"] == worker_id
                         and task["fence"] == fence and task["lease_until"] >= now and effect["state"] == "PREPARED")
            if not valid:
                if task:
                    db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                               (str(uuid4()), task["run_id"], task_id, worker_id, "STALE_EFFECT_REJECTED",
                                _json({"effect_id": effect_id, "fence": fence, "current_fence": task["fence"]}), now))
                db.commit()
                return False
            db.execute("UPDATE effect SET state='COMMITTED',result_json=?,updated_at=? WHERE effect_id=?",
                       (_json(result), now, effect_id))
            db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                       (str(uuid4()), task["run_id"], task_id, worker_id, "EFFECT_COMMITTED",
                        _json({"effect_id": effect_id}), now))
            db.commit()
        return True

    def record_qa(self, run_id: str, contract_version: str, status: str, result: dict) -> str:
        if status not in {"PASS", "FAIL", "UNKNOWN", "ERROR"} or type(result) is not dict:
            raise ValueError("invalid QA result")
        qa_id, now = str(uuid4()), time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("SELECT status,workflow_id FROM run WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                db.rollback()
                raise KeyError("unknown run")
            if run["status"] != "QA_PENDING":
                db.rollback()
                raise RuntimeError("QA can only be recorded for a completed QA_PENDING run")
            tasks = db.execute("SELECT status FROM task WHERE run_id=?", (run_id,)).fetchall()
            if not tasks or any(task["status"] != "SUCCEEDED" for task in tasks):
                db.rollback()
                raise RuntimeError("QA requires every task in the run to have succeeded")
            if db.execute("SELECT 1 FROM qa_result WHERE run_id=? LIMIT 1", (run_id,)).fetchone():
                db.rollback()
                raise RuntimeError("QA is already recorded for this run")
            if result.get("run_id") != run_id:
                db.rollback()
                raise RuntimeError("QA result must be bound to the same run ID")
            from .order_target import WORKFLOW as ORDER_WORKFLOW, CONTRACT as ORDER_CONTRACT
            from .order_checker import validate_order_pass
            exclusive = {"configured-synthetic-reservation": "p3-configured-current-run-v1", ORDER_WORKFLOW: ORDER_CONTRACT}
            expected = exclusive.get(run["workflow_id"])
            if ((expected is not None and contract_version != expected)
                    or (expected is None and contract_version in exclusive.values())):
                db.rollback()
                raise RuntimeError("QA contract must match the configured workflow")
            if status == "PASS":
                if contract_version == ORDER_CONTRACT:
                    valid_pass = validate_order_pass(db,run_id,contract_version,result)
                elif contract_version == QA_CONTRACT:
                    valid_pass = _validate_pass_evidence(db, run_id, contract_version, result)
                else:
                    valid_pass = _validate_p3_pass_evidence(db, run_id, contract_version, result)
                if not valid_pass:
                    db.rollback()
                    raise RuntimeError("PASS requires valid run-bound checker evidence")
            db.execute("INSERT INTO qa_result VALUES (?,?,?,?,?,?)", (qa_id, run_id, contract_version, status, _json(result), now))
            final = "SUCCEEDED" if status == "PASS" else "BLOCKED"
            db.execute("UPDATE run SET status=?,updated_at=? WHERE run_id=?", (final, now, run_id))
            db.execute("INSERT INTO audit_event VALUES (?,?,?,?,?,?,?)",
                       (str(uuid4()), run_id, None, None, "QA_RECORDED", _json({"qa_id": qa_id, "status": status}), now))
            db.commit()
        return qa_id
