"""Pre-registered local scheduling stress experiment with real worker processes."""
from __future__ import annotations
import argparse,hashlib,json,os,subprocess,sys,time
from pathlib import Path
from .store import Store
from .workflow import make_reservation_tasks
from .runner import ROOT,DEFAULT_REPLAY_ROOT,_start_replay_service,_worker_command,_run_worker,_crash_after_external_response
from .replay_adapter import run_replay,_verify_replay_source
from .actual_run_checker import check_actual_run


def _kill_policy_after_claim(db,run_id,worker,lease,marker):
    cmd=_worker_command(db,run_id,worker,"policy",lease)+["--pause-before-handler-marker",str(marker)]
    p=subprocess.Popen(cmd,cwd=ROOT,env={**os.environ,"PYTHONPATH":str(ROOT/"src")},stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf8")
    try:
        deadline=time.monotonic()+10
        while time.monotonic()<deadline and not marker.exists():
            if p.poll() is not None: raise RuntimeError("pre-handler worker exited")
            time.sleep(.01)
        if not marker.exists(): raise TimeoutError("pre-handler crash marker missing")
        payload=json.loads(marker.read_text(encoding="utf8"));p.kill();out,err=p.communicate(timeout=5)
        return {"pid":p.pid,"return_code":p.returncode,"marker":payload,"stderr_type":"empty" if not err else "nonempty"}
    finally:
        if p.poll() is None:p.kill();p.communicate(timeout=5)


def _wait_expiry(store,run_id,key):
    task=next(t for t in store.get_run(run_id)["tasks"] if t["task_key"]==key)
    time.sleep(max(0,task["lease_until"]-time.time())+.08)
    return task


def _execute_one(store,db,base,replay_root,out,entry,lease):
    i,mode=entry["index"],entry["mode"];prefix=f"p1-{i:02d}-{mode}";run_id=store.create_run("synthetic-reservation-retry","1",make_reservation_tasks(mode,base));started=time.perf_counter();crashes=[];workers=[];old_claims=[]
    extra="policy_post_claim_pre_handler" in entry["interruptions"]
    if extra:
        a=_kill_policy_after_claim(db,run_id,prefix+"-policy-old",lease,out/f"{prefix}-policy.marker.json");old=_wait_expiry(store,run_id,"policy");old_claims.append(old);crashes.append({"task":"policy","point":"post_claim_pre_handler",**a});w=_run_worker(db,run_id,prefix+"-policy-new","policy",lease);workers.append({"task":"policy",**w})
    else:workers.append({"task":"policy",**_run_worker(db,run_id,prefix+"-policy","policy",lease)})
    workers.append({"task":"inventory_before",**_run_worker(db,run_id,prefix+"-before","inventory_before",lease)})
    if any(w["return_code"]!=0 or not w["result"].get("success") for w in workers):raise RuntimeError("precheck failed")
    killed=_crash_after_external_response(db,run_id,prefix+"-reserve-old","reserve",lease,out/f"{prefix}-reserve.marker.json");old=_wait_expiry(store,run_id,"reserve");old_claims.append(old);crashes.append({"task":"reserve","point":"post_response_pre_receipt",**killed})
    workers.append({"task":"reserve",**_run_worker(db,run_id,prefix+"-reserve-new","reserve",lease)})
    workers.append({"task":"inventory_after",**_run_worker(db,run_id,prefix+"-after","inventory_after",lease)})
    if any(w["return_code"]!=0 or not w["result"].get("success") for w in workers):raise RuntimeError("worker completion failed")
    snapshot=store.get_run(run_id);booked=next(t for t in snapshot["tasks"] if t["task_key"]=="inventory_after")["result"]["body"]["reserved"]
    fixed=run_replay(ROOT/"fixtures"/("replay-reservation-fault.json" if mode=="faulty" else "replay-reservation-normal.json"),base+"/"+mode,replay_root);fixed["target"]="fixed_fixture_contract_not_current_run";fixed["fixture_source_run_id"]=json.loads((ROOT/"fixtures"/("replay-reservation-fault.json" if mode=="faulty" else "replay-reservation-normal.json")).read_text(encoding="utf8"))["source_run_id"]
    actual=check_actual_run(snapshot,base+"/"+mode);statuses=[fixed["qa_status"],actual["qa_status"]];aggregate="PASS" if statuses==["PASS","PASS"] else "ERROR" if "ERROR" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "FAIL"
    qa={"run_id":run_id,"contract_version":"combined-replay-and-actual-run-v1","qa_status":aggregate,"checks":{"fixed_sample_replay":fixed,"actual_run_evidence":actual}}
    store.record_qa(run_id,qa["contract_version"],aggregate,qa)
    probes=[]
    for old in old_claims:
        reject=not store.finish_task(old["lease_owner"],old["task_id"],old["fence"],{"synthetic_stale_probe":True});effect_reject=None
        if old["task_key"]=="reserve":
            effect=next(e for e in snapshot["effects"] if e["task_id"]==old["task_id"]);effect_reject=not store.complete_effect(old["lease_owner"],old["task_id"],old["fence"],effect["effect_id"],{"synthetic_stale_probe":True})
        probes.append({"task":old["task_key"],"old_fence":old["fence"],"stale_finish_rejected":reject,"stale_effect_rejected":effect_reject})
    final=store.get_run(run_id);return {"index":i,"mode":mode,"run_id":run_id,"elapsed_seconds":round(time.perf_counter()-started,6),"booked":booked,"crashes":crashes,"worker_processes":workers,"stale_probes":probes,"qa":qa,"run_status":final["status"],"tasks":final["tasks"],"attempts":final["attempts"],"effects":final["effects"],"audit_events":final["audit_events"],"expectation_met":(booked==1 and aggregate=="PASS" and final["status"]=="SUCCEEDED") if mode=="normal" else (booked==2 and aggregate=="FAIL" and final["status"]=="BLOCKED")}


def main():
    ap=argparse.ArgumentParser();ap.add_argument("--plan",required=True);ap.add_argument("--out",required=True);ap.add_argument("--baseline-only",action="store_true");a=ap.parse_args();plan_path=Path(a.plan).resolve();plan=json.loads(plan_path.read_text(encoding="utf8"));out=Path(a.out).resolve();out.mkdir(parents=True,exist_ok=False);db=out/"scheduler.sqlite3";replay_root=DEFAULT_REPLAY_ROOT;started=time.perf_counter()
    for n in ("replay-reservation-normal.json","replay-reservation-fault.json"):
        if not _verify_replay_source(ROOT/"fixtures"/n,replay_root):raise RuntimeError("frozen source invalid")
    entries=[x for x in plan["runs"] if x["index"]==plan["baseline_negative_control_index"]] if a.baseline_only else plan["runs"]
    service,base=_start_replay_service(replay_root);cases=[];errors=[]
    try:
        with Store(db) as store:
            for entry in entries:
                try:
                    case=_execute_one(store,db,base,replay_root,out,entry,plan["lease_seconds"]);cases.append(case)
                    with (out/"cases.jsonl").open("a",encoding="utf8") as f:f.write(json.dumps(case,separators=(",",":"))+"\n")
                    print(json.dumps({"index":case["index"],"mode":case["mode"],"booked":case["booked"],"qa":case["qa"]["qa_status"],"status":case["run_status"],"interruptions":len(case["crashes"]),"expected":case["expectation_met"]}),flush=True)
                except Exception as exc:
                    errors.append({"index":entry["index"],"type":type(exc).__name__,"message":str(exc)});print(json.dumps(errors[-1]),flush=True);break
    finally:
        service.terminate();service.wait(timeout=5)
    summary={"plan_sha256":hashlib.sha256(plan_path.read_bytes()).hexdigest(),"baseline_only":a.baseline_only,"elapsed_seconds":round(time.perf_counter()-started,6),"planned_runs":len(entries),"completed_cases":len(cases),"errors":errors,"business_tasks_succeeded":sum(t["status"]=="SUCCEEDED" for c in cases for t in c["tasks"]),"normal_runs_succeeded":sum(c["mode"]=="normal" and c["run_status"]=="SUCCEEDED" for c in cases),"faulty_runs_blocked":sum(c["mode"]=="faulty" and c["run_status"]=="BLOCKED" for c in cases),"process_interruptions":sum(len(c["crashes"]) for c in cases),"lease_expired_attempts":sum(at["status"]=="LEASE_EXPIRED" for c in cases for at in c["attempts"]),"normal_duplicate_reservations":sum(max(0,c["booked"]-1) for c in cases if c["mode"]=="normal"),"faulty_extra_reservations":sum(max(0,c["booked"]-1) for c in cases if c["mode"]=="faulty"),"unfinished_or_orphan_tasks":sum(t["status"] not in {"SUCCEEDED","FAILED"} for c in cases for t in c["tasks"]),"stale_task_finishes_rejected":sum(p["stale_finish_rejected"] for c in cases for p in c["stale_probes"]),"stale_effect_receipts_rejected":sum(p["stale_effect_rejected"] is True for c in cases for p in c["stale_probes"]),"all_expectations_met":len(cases)==len(entries) and not errors and all(c["expectation_met"] for c in cases)}
    (out/"summary.json").write_text(json.dumps(summary,indent=2)+"\n",encoding="utf8");print(json.dumps(summary),flush=True);raise SystemExit(0 if summary["all_expectations_met"] else 1)

if __name__=="__main__":main()
