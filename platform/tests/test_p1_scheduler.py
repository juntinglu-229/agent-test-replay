import json,os,subprocess,sys
from pathlib import Path
from copy import deepcopy
from agent_reliability_poc.actual_run_checker import check_actual_run
from test_actual_checker_business import checker_fixture
ROOT=Path(__file__).resolve().parents[1]


def test_real_policy_pre_handler_takeover_passes_dual_gate(tmp_path):
    env={**os.environ,"PYTHONPATH":str(ROOT/"src")}
    out=tmp_path/"run"
    p=subprocess.run([sys.executable,"-m","agent_reliability_poc.p1_benchmark","--plan",str(ROOT/"fixtures/p1-plan.json"),"--out",str(out),"--baseline-only"],cwd=ROOT,env=env,capture_output=True,text=True,encoding="utf8",timeout=35)
    assert p.returncode==0,p.stdout+p.stderr
    c=json.loads((out/"cases.jsonl").read_text(encoding="utf8"));assert c["qa"]["qa_status"]=="PASS" and c["booked"]==1
    assert len(c["crashes"])==2 and all(x["return_code"]!=0 for x in c["crashes"])
    assert all(x["stale_finish_rejected"] for x in c["stale_probes"])
    old,new=[a for a in c["attempts"] if "policy" in a["worker_id"]]
    assert [old["fence"],new["fence"]]==[1,2] and [old["status"],new["status"]]==["LEASE_EXPIRED","SUCCEEDED"]


import pytest

@pytest.mark.parametrize("variant",["skipped_fence","no_expiry_audit","wrong_result","wrong_expiry_worker","too_early_expiry"])
def test_invalid_policy_takeover_trace_is_unknown(checker_fixture,variant):
    run,base,server=checker_fixture;assert check_actual_run(run,base)["qa_status"]=="PASS"
    policy=next(t for t in run["tasks"] if t["task_key"]=="policy");attempt=next(a for a in run["attempts"] if a["task_id"]==policy["task_id"])
    claim=next(e for e in run["audit_events"] if e["task_id"]==policy["task_id"] and e["event_type"]=="TASK_CLAIMED")
    first=deepcopy(attempt);expiry=first["started_at"]+claim["detail"]["lease_seconds"]+0.1
    first.update(status="LEASE_EXPIRED",result=None,ended_at=expiry)
    attempt.update(attempt_no=2,fence=2,worker_id="new-policy",started_at=expiry,ended_at=expiry+0.1)
    run["attempts"].append(first);policy.update(fence=2,attempt_count=2)
    expire_event={**deepcopy(claim),"event_type":"LEASE_EXPIRED","created_at":expiry,"detail":{"previous_fence":1,"new_worker":"new-policy"}}
    next_claim={**deepcopy(claim),"worker_id":"new-policy","created_at":expiry,"detail":{"attempt":2,"fence":2,"lease_seconds":0.8}}
    run["audit_events"].extend([expire_event,next_claim]);assert check_actual_run(run,base)["qa_status"]=="PASS"
    if variant=="skipped_fence":attempt["fence"]=3
    elif variant=="no_expiry_audit":run["audit_events"].remove(expire_event)
    elif variant=="wrong_result":attempt["result"]={"allowed":False}
    elif variant=="wrong_expiry_worker":expire_event["detail"]["new_worker"]="other"
    elif variant=="too_early_expiry":first["ended_at"]=first["started_at"]+0.001;attempt["started_at"]=first["ended_at"];expire_event["created_at"]=first["ended_at"];next_claim["created_at"]=first["ended_at"]
    assert check_actual_run(run,base)["qa_status"]=="UNKNOWN"
