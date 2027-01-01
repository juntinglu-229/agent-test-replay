from copy import deepcopy
import pytest
from agent_reliability_poc.store import Store, QA_CONTRACT

@pytest.mark.parametrize("variant", ["bare", "wrong_version", "missing_fixed", "missing_actual", "fixed_fail", "actual_unknown", "wrong_run", "wrong_status", "wrong_actual_run", "no_observations", "fake_booleans"])
def test_incomplete_or_forged_pass_rejected(tmp_path, variant):
    with Store(tmp_path / "gate.sqlite3") as store:
        run_id = store.create_run("gate", "1", [{"task_key":"work", "kind":"policy_check", "depends_on":[], "input":{}}])
        claim = store.claim_task("w", run_id=run_id)
        with pytest.raises(RuntimeError):
            store.record_qa(run_id, QA_CONTRACT, "PASS", {"run_id":run_id})
        assert store.finish_task("w", claim["task_id"], claim["fence"], {"done":True})
        version=QA_CONTRACT
        fixed={"qa_status":"PASS", "replay_status":"PASSED", "replay_matches":True, "return_code":0, "elapsed_seconds":0.2, "fingerprint":[], "violations":[], "target":"fixed_fixture_contract_not_current_run", "fixture_source_run_id":"agent-reliability-normal-control-v1"}
        actual={"qa_status":"PASS", "run_id":run_id, "contract_version":"actual-run-evidence-v1", "target":"current_run_live_synthetic_state", "checks":{k:True for k in ("run_trace_fence_effect_bound", "live_inventory_http_200", "live_reservation_http_200", "reservation_matches_current_run", "inventory_arithmetic_valid", "capacity_not_exceeded")}, "observed":{"scope":"s", "tool_call_id":"reserve-s", "reservation_id":"r1", "reservation":{}, "inventory":{}, "attempt_fences":[1,2], "effect_count_for_reserve":1}}
        result={"run_id":run_id, "contract_version":QA_CONTRACT, "qa_status":"PASS", "checks":{"fixed_sample_replay":fixed,"actual_run_evidence":actual}}
        if variant=="bare": result={"run_id":run_id}
        elif variant=="wrong_version": version="old"
        elif variant=="missing_fixed": del result["checks"]["fixed_sample_replay"]
        elif variant=="missing_actual": del result["checks"]["actual_run_evidence"]
        elif variant=="fixed_fail": fixed["qa_status"]="FAIL"
        elif variant=="actual_unknown": actual["qa_status"]="UNKNOWN"
        elif variant=="wrong_run": result["run_id"]="other"
        elif variant=="wrong_status": result["qa_status"]="FAIL"
        elif variant=="wrong_actual_run": actual["run_id"]="other"
        elif variant=="no_observations": del actual["observed"]
        with pytest.raises(RuntimeError): store.record_qa(run_id, version, "PASS", result)
        state=store.get_run(run_id)
        assert state["status"]=="QA_PENDING" and state["qa_results"]==[]
        store.record_qa(run_id, QA_CONTRACT, "ERROR", {"run_id":run_id})
        assert store.get_run(run_id)["status"]=="BLOCKED"
        with pytest.raises(RuntimeError): store.record_qa(run_id, QA_CONTRACT, "PASS", result)
