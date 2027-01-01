from copy import deepcopy
import time
from types import SimpleNamespace
from unittest.mock import patch
from agent_reliability_poc import store as store_module
import pytest
from agent_reliability_poc.store import Store, QA_CONTRACT
from agent_reliability_poc.workflow import make_reservation_tasks


def valid_gate_fixture(store, base_url="http://127.0.0.1:8765", scenario=None):
    # Only the synthetic unit fixture advances a controlled module-local clock.
    # The real process/lease benchmark remains on actual wall time.
    tick = [time.time() - 0.25]
    with patch.object(store_module, "time", SimpleNamespace(time=lambda: tick[0])):
        return _valid_gate_fixture(store, base_url, tick, scenario)


def _valid_gate_fixture(store, base_url, tick, scenario):
    scope = "gate-valid-scope"
    if scenario is None:
        run_id=store.create_run("synthetic-reservation-retry","1",make_reservation_tasks("normal",base_url,scope))
    else:
        from agent_reliability_poc.p3_config import scenario_sha256
        run_id=store.create_run("configured-synthetic-reservation","1",make_reservation_tasks("normal",base_url,scope,scenario_name=scenario["name"],scenario_sha256=scenario_sha256(scenario)))
    before={"http_status":200,"body":{"sku":"synthetic-slot","capacity":1,"reserved":0,"available":1}}
    after={"http_status":200,"body":{"sku":"synthetic-slot","capacity":1,"reserved":1,"available":0}}
    result={"http_status":200,"body":{"id":"r-1","sku":"synthetic-slot","quantity":1,"reused":True}}
    for key,value in [("policy",{"allowed":True,"capacity":1,"quantity":1,"rule_version":"reservation-policy-v1"}),("inventory_before",before)]:
        claim=store.claim_task("worker-"+key, run_id=run_id, task_key=key)
        assert store.finish_task(claim["worker_id"],claim["task_id"],claim["fence"],value)
    first=store.claim_task("worker-a",run_id=run_id,task_key="reserve",lease_seconds=0.05)
    effect=store.prepare_effect("worker-a",first["task_id"],first["fence"],"reserve-"+scope,{"mode":"normal","sku":"synthetic-slot","quantity":1})
    tick[0] += 0.08
    second=store.claim_task("worker-b",run_id=run_id,task_key="reserve")
    assert second["fence"]==2
    assert store.complete_effect("worker-b",second["task_id"],second["fence"],effect["effect_id"],result)
    assert store.finish_task("worker-b",second["task_id"],second["fence"],result)
    done=store.claim_task("verify",run_id=run_id,task_key="inventory_after")
    assert store.finish_task("verify",done["task_id"],done["fence"],after)
    assert store.get_run(run_id)["status"]=="QA_PENDING"
    fixed={"qa_status":"PASS","replay_status":"PASSED","replay_matches":True,"return_code":0,"elapsed_seconds":0.2,"fingerprint":[],"violations":[],"target":"fixed_fixture_contract_not_current_run","fixture_source_run_id":"agent-reliability-normal-control-v1"}
    checks={k:True for k in ("run_trace_fence_effect_bound","live_inventory_http_200","live_reservation_http_200","reservation_matches_current_run","inventory_arithmetic_valid","capacity_not_exceeded")}
    observed={"scope":scope,"tool_call_id":"reserve-"+scope,"reservation_id":"r-1","reservation":{"id":"r-1","sku":"synthetic-slot","quantity":1,"status":"held","tool_call_id":"reserve-"+scope},"inventory":after["body"],"attempt_fences":[1,2],"effect_count_for_reserve":1}
    actual={"qa_status":"PASS","run_id":run_id,"contract_version":"actual-run-evidence-v1","target":"current_run_live_synthetic_state","checks":checks,"observed":observed}
    return run_id,{"run_id":run_id,"contract_version":QA_CONTRACT,"qa_status":"PASS","checks":{"fixed_sample_replay":fixed,"actual_run_evidence":actual}}


def test_positive_durable_fixture_passes(tmp_path):
    with Store(tmp_path/"positive.sqlite3") as store:
        run_id,qa=valid_gate_fixture(store)
        assert store.record_qa(run_id,QA_CONTRACT,"PASS",qa)
        assert store.get_run(run_id)["status"]=="SUCCEEDED"


@pytest.mark.parametrize("variant", ["missing_fixed","missing_actual","wrong_run","wrong_actual_run","wrong_version","wrong_status","fixed_fail","actual_unknown","fake_boolean","false_check","wrong_reservation_sku","reservation_quantity_true","inventory_reserved_true","inventory_available_false","inventory_capacity_true","attempt_fence_true","effect_count_true","return_code_false","elapsed_true","scope_mismatch","swapped_call_id"])
def test_single_mutation_on_known_valid_four_task_fixture(tmp_path,variant):
    with Store(tmp_path/"mutation.sqlite3") as store:
        run_id,qa=valid_gate_fixture(store)
        bad=deepcopy(qa);version=QA_CONTRACT
        fixed=bad["checks"]["fixed_sample_replay"];actual=bad["checks"]["actual_run_evidence"];obs=actual["observed"]
        if variant=="missing_fixed": del bad["checks"]["fixed_sample_replay"]
        elif variant=="missing_actual": del bad["checks"]["actual_run_evidence"]
        elif variant=="wrong_run": bad["run_id"]="other"
        elif variant=="wrong_actual_run": actual["run_id"]="other"
        elif variant=="wrong_version": version="old"
        elif variant=="wrong_status": bad["qa_status"]="FAIL"
        elif variant=="fixed_fail": fixed["qa_status"]="FAIL"
        elif variant=="actual_unknown": actual["qa_status"]="UNKNOWN"
        elif variant=="fake_boolean": actual["checks"]["capacity_not_exceeded"]=1
        elif variant=="false_check": actual["checks"]["capacity_not_exceeded"]=False
        elif variant=="wrong_reservation_sku": obs["reservation"]["sku"]="wrong"
        elif variant=="reservation_quantity_true": obs["reservation"]["quantity"]=True
        elif variant=="inventory_reserved_true": obs["inventory"]["reserved"]=True
        elif variant=="inventory_available_false": obs["inventory"]["available"]=False
        elif variant=="inventory_capacity_true": obs["inventory"]["capacity"]=True
        elif variant=="attempt_fence_true": obs["attempt_fences"][0]=True
        elif variant=="effect_count_true": obs["effect_count_for_reserve"]=True
        elif variant=="return_code_false": fixed["return_code"]=False
        elif variant=="elapsed_true": fixed["elapsed_seconds"]=True
        elif variant=="scope_mismatch": obs["scope"]="other"
        elif variant=="swapped_call_id": obs["tool_call_id"]="inventory-after-gate-valid-scope"
        else: raise AssertionError("mutation missing")
        assert bad!=qa or variant in {"wrong_version","fake_boolean","reservation_quantity_true","inventory_reserved_true","inventory_available_false","inventory_capacity_true","attempt_fence_true","effect_count_true","return_code_false"}
        with pytest.raises(RuntimeError): store.record_qa(run_id,version,"PASS",bad)
        assert store.get_run(run_id)["status"]=="QA_PENDING" and store.get_run(run_id)["qa_results"]==[]
        # The exact unmodified evidence must still succeed on that same durable run.
        assert store.record_qa(run_id,QA_CONTRACT,"PASS",qa)
        assert store.get_run(run_id)["status"]=="SUCCEEDED"
