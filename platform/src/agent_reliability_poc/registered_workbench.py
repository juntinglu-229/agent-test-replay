"""Local-only two-target panel using the unchanged P4 HTTP and queue boundaries."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from .p3_workbench import JobQueue, JOB_ID, create_server
from .registered_targets import REGISTRY, execute_registered
from .order_checker import validate_registered_scenario, registered_digest, canonical
from .registered_export import build_bundle, canonical_bytes

MODE="stage1-registered-synthetic-only"
NAMESPACE="stage1-registered-panel-v2"
TERMINAL={"SUCCEEDED","BLOCKED","ERROR","INTERRUPTED"}


class RegisteredJobQueue(JobQueue):
    def check_namespace(self, db):
        names={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "registered_namespace" in names:
            if [row[0] for row in db.execute("SELECT protocol FROM registered_namespace")]!=[NAMESPACE] or "registered_binding" not in names:
                raise RuntimeError("unsupported registered panel data namespace")
        elif names:
            raise RuntimeError("registered panel requires a separate data directory")
        else:
            db.execute("CREATE TABLE registered_namespace(protocol TEXT PRIMARY KEY)")
            db.execute("INSERT INTO registered_namespace VALUES (?)",(NAMESPACE,))
            db.execute("CREATE TABLE registered_binding(job_id TEXT PRIMARY KEY,run_id TEXT UNIQUE NOT NULL,result_sha256 TEXT NOT NULL)")

    def validate_config(self,value):
        return validate_registered_scenario(value)

    def config_digest(self,scenario):
        return registered_digest(scenario)

    def canonical_config(self,scenario):
        return canonical(validate_registered_scenario(scenario))

    def run_case(self,output,scenario):
        return execute_registered(scenario,output,lease_seconds=0.8)

    def result_digest(self,result):
        return result["registry_scenario_sha256"]

    def result_summary(self,result):
        cfg=result["scenario"];qa=result["qa"]
        actual=qa if cfg["target"]=="order_inventory_v1" else qa.get("checks",{}).get("actual_run_evidence",{})
        return {"run_id":result["run_id"],"run_status":result["run_status"],"units":result["units_observed"],
                "qa_status":qa["qa_status"],"expected_outcome_met":result["expectation_met"],"fingerprint":actual.get("fingerprint",[]),
                "checker_error":actual.get("error_code") if qa["qa_status"] in {"UNKNOWN","ERROR"} else None,
                "tasks":[{"task_key":task["task_key"],"status":task["status"],"attempt_count":task["attempt_count"],"fence":task["fence"]} for task in result["tasks"]]}

    def submission_response(self,job,created):
        return {**super().submission_response(job,created),"request_id":job["request_id"]}

    def _paths(self,job_id):
        if not JOB_ID.fullmatch(job_id):raise ValueError("invalid job identity")
        folder=self.root/job_id
        if folder.is_symlink() or folder.resolve()!=folder or folder.resolve().parent!=self.root:
            raise ValueError("untrusted job output directory")
        result=folder/"result.json";db=folder/"workflow.sqlite3"
        for path in (result,db):
            if path.is_symlink() or path.resolve()!=path or path.resolve().parent!=folder:
                raise ValueError("untrusted result path")
        return result,db

    def finish_job(self,db,row,result,state,error):
        # Persist immutable independent job->run/result binding in the same
        # SQLite transaction as the terminal queue state; never derive it later
        # from the directory (which might have been swapped).
        if result is not None and error in {None,"qa_error"}:
            try:
                result_path,workflow_path=self._paths(row["id"])
                raw=result_path.read_bytes();parsed=json.loads(raw)
                if canonical(parsed)!=canonical(result) or self.result_digest(result)!=row["scenario_sha256"]:
                    raise ValueError("result changed before binding")
                if not workflow_path.is_file() or not re.fullmatch(r"[0-9a-f-]{36}",result["run_id"]):
                    raise ValueError("invalid binding")
                db.execute("INSERT INTO registered_binding VALUES (?,?,?)",(row["id"],result["run_id"],hashlib.sha256(raw).hexdigest()))
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
                state,error="ERROR","result_binding_failed"
        super().finish_job(db,row,result,state,error)

    def read_result(self,job_id):
        if not JOB_ID.fullmatch(job_id):return None
        with self.connect() as db:
            row=db.execute("SELECT j.scenario_json,j.scenario_sha256,j.state,b.run_id,b.result_sha256 FROM job j LEFT JOIN registered_binding b ON b.job_id=j.id WHERE j.id=?",(job_id,)).fetchone()
        if row is None or row["state"] not in TERMINAL or row["state"]=="INTERRUPTED" or not row["run_id"] or not row["result_sha256"]:return None
        try:
            result_path,db_path=self._paths(job_id)
            raw=result_path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=row["result_sha256"]:return None
            value=json.loads(raw)
            if value["run_id"]!=row["run_id"]:return None
            scenario=validate_registered_scenario(json.loads(row["scenario_json"]))
            if canonical(value["scenario"])!=canonical(scenario) or self.result_digest(value)!=row["scenario_sha256"] or registered_digest(scenario)!=row["scenario_sha256"]:
                return None
            qa=value["qa"]
            if (value["workflow_id"]!=REGISTRY[scenario["target"]].workflow_id or qa["contract_version"]!=REGISTRY[scenario["target"]].qa_contract
                    or qa["run_id"]!=value["run_id"] or not re.fullmatch(r"[0-9a-f-]{36}",value["run_id"])
                    or type(value["units_observed"]) is not int or type(value["expectation_met"]) is not bool):return None
            expected_run="SUCCEEDED" if qa["qa_status"]=="PASS" else "BLOCKED"
            expected_queue="SUCCEEDED" if qa["qa_status"]=="PASS" else "BLOCKED" if qa["qa_status"] in {"FAIL","UNKNOWN"} else "ERROR"
            if value["run_status"]!=expected_run or row["state"]!=expected_queue:return None
            # The evidence file cannot substitute a previous run, even if the
            # scenario digest is identical. Check the actual local job DB.
            if not db_path.is_file():return None
            conn=sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True,timeout=1)
            try:
                runs=conn.execute("SELECT run_id,workflow_id,status FROM run").fetchall()
                if runs!=[(value["run_id"],value["workflow_id"],expected_run)]:return None
                recorded=conn.execute("SELECT contract_version,status,result_json FROM qa_result WHERE run_id=?",(value["run_id"],)).fetchall()
                if len(recorded)!=1 or recorded[0][:2]!=(qa["contract_version"],qa["qa_status"]) or canonical(json.loads(recorded[0][2]))!=canonical(qa):return None
                task_key,field=("stock_after","sold_units") if scenario["target"]=="order_inventory_v1" else ("inventory_after","reserved")
                measured=conn.execute("SELECT result_json FROM task WHERE run_id=? AND task_key=?",(value["run_id"],task_key)).fetchone()
                if measured is None or type(json.loads(measured[0])["body"][field]) is not int or json.loads(measured[0])["body"][field]!=value["units_observed"]:return None
                actual_tasks=conn.execute("SELECT task_key,status,attempt_count,fence FROM task WHERE run_id=? ORDER BY task_key",(value["run_id"],)).fetchall()
                file_tasks=sorted((t["task_key"],t["status"],t["attempt_count"],t["fence"]) for t in value["tasks"])
                if actual_tasks!=file_tasks:return None
            finally:conn.close()
            normal=scenario["mode"]=="normal"
            expectation=value["units_observed"]==scenario["quantity"]*(1 if normal else 2) and qa["qa_status"]==("PASS" if normal else "FAIL") and expected_run==("SUCCEEDED" if normal else "BLOCKED")
            if value["expectation_met"] is not expectation:return None
            self.result_summary(value)
            return value
        except (OSError,ValueError,TypeError,KeyError,AttributeError,sqlite3.Error):return None

    def export_bundle(self,job_id):
        if not JOB_ID.fullmatch(job_id):return None
        # The immutable terminal binding is checked by read_result against the
        # complete source bytes and actual workflow DB before projection.
        with self.connect() as db:
            row=db.execute("SELECT j.id,j.request_id,j.state,j.scenario_sha256,b.run_id,b.result_sha256 FROM job j JOIN registered_binding b ON b.job_id=j.id WHERE j.id=?",(job_id,)).fetchone()
        if row is None or row["state"] not in {"SUCCEEDED","BLOCKED"}:return None
        result=self.read_result(job_id)
        if result is None:return None
        try:
            bundle=build_bundle(dict(row),result)
            raw=canonical_bytes(bundle)+b"\n"
            if not 1<=len(raw)<=32768:return None
            return raw
        except (ValueError,TypeError,KeyError,IndexError,AttributeError,RecursionError):return None

    def get(self,job_id):
        job=super().get(job_id)
        if job and job["state"] in {"SUCCEEDED","BLOCKED"} and not job["evidence_available"]:
            job.update(state="ERROR",error_code="result_missing_or_mismatch")
        if job and job.get("evidence_available"):
            raw=self.export_bundle(job_id)
            if raw:
                bundle=json.loads(raw);payload=bundle["payload"]
                if payload["run_id"]==job.get("run_id") and payload["request_id_sha256"]==hashlib.sha256(job["request_id"].encode("ascii")).hexdigest() and payload["source_config_sha256"]==job["scenario_sha256"]:
                    job["export"]={"filename":f"registered-evidence-{job_id}.json",
                                   "request_id_sha256":payload["request_id_sha256"],"source_result_sha256":payload["source_result_sha256"],"payload_sha256":bundle["payload_sha256"]}
        return job

    def list(self):
        jobs=super().list()
        for job in jobs:
            if job["state"] in {"SUCCEEDED","BLOCKED"} and self.read_result(job["id"]) is None:
                job.update(state="ERROR",error_code="result_missing_or_mismatch")
        return jobs


def create_registered_server(root:Path,port:int=8893,launcher_instance=None,launcher_proof=None):
    if launcher_instance is not None and (type(launcher_instance) is not str or not re.fullmatch(r"[0-9a-f]{64}",launcher_instance)):
        raise ValueError("invalid launcher identity")
    extra={"launcher_instance":launcher_instance} if launcher_instance else None
    return create_server(root,port,queue_type=RegisteredJobQueue,page_name="registered_workbench.html",health_mode=MODE,health_extra=extra,launcher_proof=launcher_proof,exclusive_bind=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8893)
    parser.add_argument("--data",type=Path,default=Path("data/stage1-registered-panel"))
    args=parser.parse_args()
    if not 1024<=args.port<=65535:parser.error("port must be between 1024 and 65535")
    server=create_registered_server(args.data,args.port)
    print(f"Registered synthetic target panel http://127.0.0.1:{server.server_port}/",flush=True)
    try:server.serve_forever()
    finally:server.server_close();server.jobs.close()


if __name__=="__main__":main()
