"""Closed synthetic target registry and shared real execution/recovery orchestrator."""
from __future__ import annotations
import argparse
import json
import time
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Protocol
from .p3_config import scenario_sha256, validate_scenario
from .p3_target import ConfiguredReservationTarget
from .workflow import make_reservation_tasks
from .actual_run_checker import check_actual_run
from .order_checker import check_order_run, registered_digest, validate_registered_scenario, canonical
from .order_target import OrderInventoryTarget, make_order_tasks, WORKFLOW, CONTRACT
from .runner import _run_worker, _crash_after_external_response
from .store import Store
from .worker import _local_request


class LocalTarget(Protocol):
    base_url: str
    def close(self) -> None: ...


@dataclass(frozen=True)
class Adapter:
    workflow_id: str
    qa_contract: str
    task_keys: tuple[str,str,str,str]
    target: Callable[[dict],LocalTarget]
    tasks: Callable[[dict,str],list[dict]]
    qa: Callable[[dict,dict],dict]
    measured_units: Callable[[dict],int]
    current_units: Callable[[dict],int]


def _reservation_cfg(config):
    return validate_scenario({"schema_version":1,"name":config["name"],"mode":config["mode"],
        "capacity":config["limit"],"quantity":config["quantity"],"invariants":["capacity_not_exceeded","retry_is_idempotent"]})


def _reservation_tasks(cfg, origin):
    c=_reservation_cfg(cfg)
    return make_reservation_tasks(c["mode"],origin,capacity=c["capacity"],quantity=c["quantity"],
                                  scenario_name=c["name"],scenario_sha256=scenario_sha256(c))


def _reservation_qa(snapshot,cfg):
    c=_reservation_cfg(cfg);digest=scenario_sha256(c)
    ri=next(t["input"] for t in snapshot["tasks"] if t["task_key"]=="reserve")
    actual=check_actual_run(snapshot,ri["base_url"]+"/"+c["mode"])
    actual["scenario_binding_verified"]=all(t["input"].get("scenario_name")==c["name"] and t["input"].get("scenario_sha256")==digest for t in snapshot["tasks"])
    actual["scenario_sha256"]=digest
    if not actual["scenario_binding_verified"]:actual["qa_status"]="UNKNOWN";actual["error_code"]="scenario_hash_binding_mismatch"
    return {"run_id":snapshot["run_id"],"scenario_sha256":digest,"scenario":c,"contract_version":"p3-configured-current-run-v1",
             "qa_status":actual["qa_status"],"checks":{"actual_run_evidence":actual}}


def _before_retry(data,path,field):
    response=_local_request(data["base_url"],data["mode"],path,"GET",data["scope"],f"proof-after-kill-{data['scope']}")
    if response["http_status"]!=200 or type(response["body"][field]) is not int:raise RuntimeError("cannot verify committed synthetic target before retry")
    return response["body"][field]


def _final_units(snapshot,key,field):
    return next(t["result"]["body"][field] for t in snapshot["tasks"] if t["task_key"]==key)


REGISTRY=MappingProxyType({
    "reservation_v1":Adapter("configured-synthetic-reservation","p3-configured-current-run-v1",("policy","inventory_before","reserve","inventory_after"),
        lambda c:ConfiguredReservationTarget(c["mode"],c["limit"]),_reservation_tasks,_reservation_qa,
        lambda s:_final_units(s,"inventory_after","reserved"),lambda i:_before_retry(i,"/inventory/synthetic-slot","reserved")),
    "order_inventory_v1":Adapter(WORKFLOW,CONTRACT,("policy","stock_before","checkout","stock_after"),
        lambda c:OrderInventoryTarget(c["mode"],c["limit"]),lambda c,url:make_order_tasks(c,url,registered_digest(c)),
        check_order_run,lambda s:_final_units(s,"stock_after","sold_units"),lambda i:_before_retry(i,"/stock","sold_units")),
})


def execute_registered(config: object, evidence_dir:str|Path, lease_seconds:float=0.8) -> dict:
    cfg=validate_registered_scenario(config)
    adapter=REGISTRY[cfg["target"]]
    if type(lease_seconds) not in {int,float} or not 0.4<=lease_seconds<=5:raise ValueError("unsupported stage lease")
    out=Path(evidence_dir).resolve();out.mkdir(parents=True,exist_ok=False);db_path=out/"workflow.sqlite3"
    target=adapter.target(cfg)
    started=time.perf_counter()
    try:
        specs=adapter.tasks(cfg,target.base_url)
        by_key={x["task_key"]:x for x in specs}
        policy,before,commit,after=adapter.task_keys
        with Store(db_path) as store:
            run_id=store.create_run(adapter.workflow_id,"1",specs)
            def verify_binding():
                rows=store.get_run(run_id)["tasks"]
                if len(rows)!=len(specs) or not all(canonical({k:t[k] for k in ("task_key","kind","depends_on","input")})==canonical(by_key[t["task_key"]]) for t in rows):
                    raise RuntimeError("durable validated scenario differs before worker execution")
            def work(key,worker):
                verify_binding()
                result=_run_worker(db_path,run_id,worker,key,lease_seconds)
                if result["return_code"]!=0 or not result["result"].get("success"):
                    raise RuntimeError(f"worker failed: {key}")
                return result
            pre=[work(policy,"stage-policy"),work(before,"stage-before")]
            verify_binding()
            crash=_crash_after_external_response(db_path,run_id,"stage-crash",commit,lease_seconds,out/"external-commit-marker.json")
            if crash["return_code"]==0 or crash["marker"]["status"]!=503:raise RuntimeError("controlled crash point did not return 503")
            mid=store.get_run(run_id);row=next(t for t in mid["tasks"] if t["task_key"]==commit)
            effects=mid["effects"]
            if len(effects)!=1 or effects[0]["state"]!="PREPARED" or effects[0]["result"] is not None or row["status"]!="RUNNING" or row["fence"]!=1:
                raise RuntimeError("crash did not leave an uncommitted local receipt")
            observed_after_kill=adapter.current_units(row["input"])
            if observed_after_kill!=cfg["quantity"]:raise RuntimeError("live target not committed at crash point")
            time.sleep(max(0.0,row["lease_until"]-time.time())+0.08)
            takeover=work(commit,"stage-takeover")
            # Attempt writes from the terminated old fence after real takeover. Both must reject.
            stale_receipt=store.complete_effect("stage-crash",row["task_id"],1,effects[0]["effect_id"],{"stale":True})
            stale_finish=store.finish_task("stage-crash",row["task_id"],1,{"stale":True})
            if stale_receipt or stale_finish:raise RuntimeError("old fencing token accepted")
            post=work(after,"stage-after")
            verify_binding()
            snapshot=store.get_run(run_id);qa=adapter.qa(snapshot,cfg)
            store.record_qa(run_id,adapter.qa_contract,qa["qa_status"],qa)
            final=store.get_run(run_id);units=adapter.measured_units(final)
            normal=cfg["mode"]=="normal";expected_units=cfg["quantity"]*(1 if normal else 2)
            result={"contract_version":"registered-target-execution-v1","scenario":cfg,"registry_scenario_sha256":registered_digest(cfg),
                    "workflow_id":adapter.workflow_id,"run_id":run_id,"run_status":final["status"],"units_observed":units,
                    "crash":crash,"committed_units_before_retry":observed_after_kill,"receipt_before_retry":"PREPARED",
                    "takeover":takeover,"stale_finish_rejected":not stale_finish,"stale_effect_rejected":not stale_receipt,
                    "precheck_workers":pre,"postcheck_worker":post,"qa":qa,"tasks":final["tasks"],"effects":final["effects"],
                    "attempts":final["attempts"],"audit_events":final["audit_events"],
                    "expectation_met":(units==expected_units and qa["qa_status"]==("PASS" if normal else "FAIL")
                                       and final["status"]==("SUCCEEDED" if normal else "BLOCKED")),
                    "elapsed_seconds":round(time.perf_counter()-started,6)}
            temporary=out/"result.tmp"
            temporary.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
            temporary.replace(out/"result.json")
            return result
    except Exception as exc:
        (out/"failure.json").write_text(json.dumps({"type":type(exc).__name__,"error":str(exc)[:200]},indent=2),encoding="utf8")
        raise
    finally:
        target.close()


def scenario(target,mode,limit,quantity):
    return {"schema_version":1,"target":target,"name":f"{target}-{mode}-{limit}-{quantity}","mode":mode,"limit":limit,"quantity":quantity}


def run_matrix(out):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False)
    rows=[]
    for target in REGISTRY:
        for mode in ("normal","faulty"):
            for limit,qty in ((1,1),(8,3)):
                cfg=scenario(target,mode,limit,qty);name=cfg["name"];result=execute_registered(cfg,out/name)
                row={k:result[k] for k in ("scenario","run_id","workflow_id","run_status","units_observed","expectation_met","registry_scenario_sha256")}
                row["qa_status"]=result["qa"]["qa_status"]
                row["fingerprint"]=result["qa"].get("fingerprint",result["qa"].get("checks",{}).get("actual_run_evidence",{}).get("fingerprint",[]))
                rows.append(row);print(json.dumps(row),flush=True)
    report={"planned_cases":8,"completed_cases":len(rows),"all_expectations_met":all(r["expectation_met"] for r in rows),"rows":rows}
    (out/"summary.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest="command",required=True)
    one=sub.add_parser("run");one.add_argument("--target",choices=list(REGISTRY),required=True);one.add_argument("--mode",choices=["normal","faulty"],required=True)
    one.add_argument("--limit",type=int,required=True);one.add_argument("--quantity",type=int,required=True);one.add_argument("--out",type=Path,required=True)
    matrix=sub.add_parser("matrix");matrix.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    if args.command=="matrix":ok=run_matrix(args.out)["all_expectations_met"]
    else:
        cfg=scenario(args.target,args.mode,args.limit,args.quantity);r=execute_registered(cfg,args.out);ok=r["expectation_met"]
        print(json.dumps({k:r[k] for k in ("run_id","run_status","units_observed","expectation_met")}))
    if not ok:raise SystemExit(1)


if __name__=="__main__":main()
