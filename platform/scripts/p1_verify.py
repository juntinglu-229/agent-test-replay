"""Read-only independent verification of the archived P1 JSONL/SQLite evidence."""
from __future__ import annotations
import argparse,collections,hashlib,json,sqlite3
from pathlib import Path


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def verify(plan_path,out):
    plan=json.loads(plan_path.read_text(encoding="utf8"));summary=json.loads((out/"summary.json").read_text(encoding="utf8"));cases=[json.loads(x) for x in (out/"cases.jsonl").read_text(encoding="utf8").splitlines()]
    assert summary["plan_sha256"]==sha(plan_path) and not summary["baseline_only"]
    assert len(cases)==len(plan["runs"])==25 and not summary["errors"]
    db=sqlite3.connect((out/"scheduler.sqlite3").resolve().as_uri()+"?mode=ro&immutable=1",uri=True);db.row_factory=sqlite3.Row;tasks=[];metrics=collections.Counter()
    try:
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok" and not db.execute("PRAGMA foreign_key_check").fetchall()
        counts={t:db.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in ("run","task","attempt","effect","qa_result","audit_event")}
        assert counts=={"run":25,"task":100,"attempt":130,"effect":25,"qa_result":25,"audit_event":390}
        for expected,case in zip(plan["runs"],cases):
            assert (case["index"],case["mode"])==(expected["index"],expected["mode"])
            rid=case["run_id"];run=db.execute("SELECT * FROM run WHERE run_id=?",(rid,)).fetchone();assert run["status"]==case["run_status"]
            persisted={x["task_id"]:dict(x) for x in db.execute("SELECT * FROM task WHERE run_id=?",(rid,))};assert len(persisted)==4
            for t in case["tasks"]:
                d=persisted[t["task_id"]];assert t["status"]==d["status"]=="SUCCEEDED" and d["lease_owner"] is None and d["lease_until"] is None and json.loads(d["result_json"])==t["result"]
                attempts=[dict(a) for a in db.execute("SELECT * FROM attempt WHERE task_id=? ORDER BY attempt_no",(t["task_id"],))];assert all(a["status"]=="LEASE_EXPIRED" for a in attempts[:-1]) and attempts[-1]["status"]=="SUCCEEDED"
                assert [a["fence"] for a in attempts]==list(range(1,len(attempts)+1)) and t["fence"]==attempts[-1]["fence"]
                tasks.append({"run_index":case["index"],"mode":case["mode"],"run_id":rid,"task_id":t["task_id"],"task_key":t["task_key"],"status":t["status"],"fence":t["fence"],"attempt_statuses":[a["status"] for a in attempts],"result":t["result"]})
                metrics["business_tasks_succeeded"]+=1;metrics["lease_expired_attempts"]+=len(attempts)-1
            effect=db.execute("SELECT * FROM effect WHERE run_id=?",(rid,)).fetchall();assert len(effect)==1 and effect[0]["state"]=="COMMITTED"
            reserve=next(t for t in case["tasks"] if t["task_key"]=="reserve");assert effect[0]["idempotency_key"]==reserve["input"]["tool_call_id"] and json.loads(effect[0]["result_json"])==reserve["result"]
            qa=db.execute("SELECT * FROM qa_result WHERE run_id=?",(rid,)).fetchall();assert len(qa)==1 and json.loads(qa[0]["result_json"])==case["qa"]
            fixed=case["qa"]["checks"]["fixed_sample_replay"];actual=case["qa"]["checks"]["actual_run_evidence"]
            booked=next(t for t in case["tasks"] if t["task_key"]=="inventory_after")["result"]["body"]["reserved"];assert booked==case["booked"]==actual["observed"]["inventory"]["reserved"] and actual["run_id"]==rid
            if case["mode"]=="normal":
                assert booked==1 and fixed["qa_status"]==actual["qa_status"]==qa[0]["status"]=="PASS" and run["status"]=="SUCCEEDED";metrics["normal_runs_succeeded"]+=1
            else:
                assert booked==2 and fixed["qa_status"]==actual["qa_status"]==qa[0]["status"]=="FAIL" and run["status"]=="BLOCKED" and len(actual["fingerprint"])==2;metrics["faulty_runs_blocked"]+=1;metrics["faulty_extra_reservations"]+=booked-1
            assert len(case["crashes"])==len(expected["interruptions"])
            for c in case["crashes"]:
                successor=next(w for w in case["worker_processes"] if w["task"]==c["task"]);assert c["return_code"]!=0 and successor["pid"]!=c["pid"] and successor["result"]["fence"]==2 and successor["return_code"]==0 and successor["result"]["success"] is True
                marker=out/f"p1-{case['index']:02d}-{case['mode']}-{c['task']}.marker.json";assert json.loads(marker.read_text(encoding="utf8"))==c["marker"]
                metrics["process_interruptions"]+=1
            assert all(p["stale_finish_rejected"] for p in case["stale_probes"])
            metrics["stale_task_finishes_rejected"]+=sum(p["stale_finish_rejected"] for p in case["stale_probes"]);metrics["stale_effect_receipts_rejected"]+=sum(p["stale_effect_rejected"] is True for p in case["stale_probes"])
        audit=dict(db.execute("SELECT event_type,count(*) FROM audit_event GROUP BY event_type"));assert audit["STALE_RESULT_REJECTED"]==30 and audit["STALE_EFFECT_REJECTED"]==25 and audit["LEASE_EXPIRED"]==30
        assert db.execute("SELECT count(*) FROM task WHERE status IN ('RUNNING','PENDING') OR lease_owner IS NOT NULL OR lease_until IS NOT NULL").fetchone()[0]==0
        for field,value in plan["expected"].items():assert metrics[field]==value,(field,metrics[field],value)
        assert len({x["task_id"] for x in tasks})==100 and len({c["run_id"] for c in cases})==25
        return {"contract":"p1-independent-archive-verification-v1","database_counts":counts,"audit_counts":audit,"metrics":{k:metrics[k] for k in plan["expected"]},"plan_sha256":sha(plan_path),"cases_sha256":sha(out/"cases.jsonl"),"database_sha256":sha(out/"scheduler.sqlite3"),"summary_sha256":sha(out/"summary.json"),"sqlite_integrity":"ok","foreign_key_errors":0,"all_expected_metrics_verified":True},tasks
    finally:db.close()

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--plan",type=Path,required=True);p.add_argument("--out",type=Path,required=True);p.add_argument("--save",type=Path);a=p.parse_args();v,tasks=verify(a.plan,a.out);print(json.dumps(v,indent=2))
    if a.save:
        a.save.mkdir(exist_ok=False,parents=True);(a.save/"verification.json").write_text(json.dumps(v,indent=2)+"\n",encoding="utf8");(a.save/"tasks.jsonl").write_text("".join(json.dumps(t,separators=(",",":"))+"\n" for t in tasks),encoding="utf8")
