from concurrent.futures import ThreadPoolExecutor

from agent_reliability_poc.store import Store


def test_versioned_workflow_dag_survives_store_reopen(tmp_path):
    database = tmp_path / "workflow.sqlite3"
    specs = [
        {"task_key": "lookup", "kind": "inventory_read", "depends_on": [], "input": {"sku": "synthetic-slot"}},
        {"task_key": "policy", "kind": "policy_check", "depends_on": [], "input": {"max_quantity": 1}},
        {"task_key": "reserve", "kind": "reservation_create", "depends_on": ["lookup", "policy"], "input": {"quantity": 1}},
    ]
    with Store(database) as store:
        run_id = store.create_run("reservation-retry", "1", specs)
        run = store.get_run(run_id)
        assert run["workflow_id"] == "reservation-retry"
        assert run["workflow_version"] == "1"
        assert {row["task_key"] for row in run["tasks"]} == {"lookup", "policy", "reserve"}
        reserve = next(row for row in run["tasks"] if row["task_key"] == "reserve")
        assert reserve["depends_on"] == ["lookup", "policy"]
        assert reserve["status"] == "PENDING"

    with Store(database) as store:
        restored = store.get_run(run_id)
        assert restored["run_id"] == run_id
        assert len(restored["tasks"]) == 3
        assert restored["status"] == "PENDING"
from agent_reliability_poc.store import Store


def test_scheduler_respects_dag_and_fencing_rejects_old_worker(tmp_path):
    specs = [
        {"task_key": "lookup", "kind": "inventory_read", "depends_on": [], "input": {}},
        {"task_key": "policy", "kind": "policy_check", "depends_on": [], "input": {}},
        {"task_key": "reserve", "kind": "reservation_create", "depends_on": ["lookup", "policy"], "input": {}},
    ]
    with Store(tmp_path / "scheduler.sqlite3") as store:
        run_id = store.create_run("reservation-retry", "1", specs)
        first = store.claim_task("worker-a", run_id=run_id, task_key="lookup", lease_seconds=1)
        assert first and first["fence"] == 1
        assert store.claim_task("worker-b", run_id=run_id, task_key="reserve", lease_seconds=1) is None
        assert store.finish_task("worker-a", first["task_id"], first["fence"], {"reserved": 0})
        second = store.claim_task("worker-b", run_id=run_id, task_key="policy", lease_seconds=1)
        assert second and second["fence"] == 1
        assert store.finish_task("worker-b", second["task_id"], second["fence"], {"allowed": True})
        reserve = store.claim_task("worker-c", run_id=run_id, task_key="reserve", lease_seconds=1)
        assert reserve and reserve["depends_on"] == ["lookup", "policy"]
        assert not store.finish_task("worker-a", reserve["task_id"], reserve["fence"] - 1, {"reserved": 99})
        snapshot = store.get_run(run_id)
        assert next(task for task in snapshot["tasks"] if task["task_key"] == "reserve")["status"] == "RUNNING"
        assert any(event["event_type"] == "STALE_RESULT_REJECTED" for event in snapshot["audit_events"])
import time
from agent_reliability_poc.store import Store


def test_expired_lease_is_taken_over_with_monotonic_fence(tmp_path):
    spec = [{"task_key": "only", "kind": "policy_check", "depends_on": [], "input": {}}]
    with Store(tmp_path / "lease.sqlite3") as store:
        run_id = store.create_run("lease-demo", "1", spec)
        old = store.claim_task("worker-old", run_id=run_id, lease_seconds=0.08)
        assert old
        time.sleep(0.1)
        new = store.claim_task("worker-new", run_id=run_id, task_key="only", lease_seconds=1)
        assert new and new["task_id"] == old["task_id"]
        assert new["fence"] == old["fence"] + 1
        assert not store.finish_task("worker-old", old["task_id"], old["fence"], {"late": True})
        restored = store.get_run(run_id)
        task = restored["tasks"][0]
        assert task["lease_owner"] == "worker-new"
        assert any(event["event_type"] == "LEASE_EXPIRED" for event in restored["audit_events"])
from agent_reliability_poc.store import Store


def test_effect_prepare_is_reused_across_fenced_attempts(tmp_path):
    with Store(tmp_path / "effect.sqlite3") as store:
        run_id = store.create_run("effect-demo", "1", [
            {"task_key": "reserve", "kind": "reservation_create", "depends_on": [], "input": {"quantity": 1}}
        ])
        first = store.claim_task("worker-a", run_id=run_id, task_key="reserve", lease_seconds=0.08)
        prepared = store.prepare_effect(first["worker_id"], first["task_id"], first["fence"],
                                        "reserve-key-1", {"quantity": 1})
        assert prepared["state"] == "PREPARED"
        time.sleep(0.1)
        second = store.claim_task("worker-b", run_id=run_id, task_key="reserve", lease_seconds=1)
        retried = store.prepare_effect(second["worker_id"], second["task_id"], second["fence"],
                                       "reserve-key-1", {"quantity": 1})
        assert retried["effect_id"] == prepared["effect_id"]
        assert retried["state"] == "PREPARED"
        assert store.complete_effect("worker-b", second["task_id"], second["fence"],
                                     prepared["effect_id"], {"http_status": 200, "reserved": 1})
        assert not store.complete_effect("worker-a", first["task_id"], first["fence"],
                                         prepared["effect_id"], {"http_status": 503})
        run = store.get_run(run_id)
        assert len(run["effects"]) == 1
        assert run["effects"][0]["state"] == "COMMITTED"
import time


def test_heartbeat_extends_lease_beyond_original_expiry(tmp_path):
    with Store(tmp_path / "heartbeat.sqlite3") as store:
        run_id = store.create_run("heartbeat", "1", [
            {"task_key": "wait", "kind": "policy_check", "depends_on": [], "input": {}}
        ])
        claim = store.claim_task("heartbeat-worker", run_id=run_id, lease_seconds=0.15)
        assert store.heartbeat("heartbeat-worker", claim["task_id"], claim["fence"], lease_seconds=0.4)
        time.sleep(0.2)
        assert store.claim_task("successor", run_id=run_id, task_key="wait", lease_seconds=1) is None
        assert store.finish_task("heartbeat-worker", claim["task_id"], claim["fence"], {"alive": True})


def test_independent_dag_tasks_can_be_claimed_by_parallel_workers(tmp_path):
    with Store(tmp_path / "parallel.sqlite3") as store:
        run_id = store.create_run("parallel", "1", [
            {"task_key": "lookup", "kind": "inventory_read", "depends_on": [], "input": {}},
            {"task_key": "policy", "kind": "policy_check", "depends_on": [], "input": {}},
        ])
        with ThreadPoolExecutor(max_workers=2) as workers:
            claims = list(workers.map(lambda worker: store.claim_task(worker, run_id=run_id, lease_seconds=1),
                                      ("worker-a", "worker-b")))
        assert {claim["task_key"] for claim in claims} == {"lookup", "policy"}
        assert len({claim["task_id"] for claim in claims}) == 2

def test_qa_fail_blocks_run_and_keeps_json_evidence(tmp_path):
    with Store(tmp_path / "qa.sqlite3") as store:
        run_id = store.create_run("qa-gate", "1", [
            {"task_key": "work", "kind": "policy_check", "depends_on": [], "input": {}}
        ])
        claim = store.claim_task("worker", run_id=run_id, task_key="work", lease_seconds=1)
        assert store.finish_task("worker", claim["task_id"], claim["fence"], {"done": True})
        store.record_qa(run_id, "replay-cli-v1", "FAIL", {"run_id": run_id,
                                                              "fingerprint": ["synthetic|duplicate"]})
        restored = store.get_run(run_id)
        assert restored["status"] == "BLOCKED"
        assert restored["qa_results"][0]["status"] == "FAIL"
        assert restored["qa_results"][0]["result"]["fingerprint"] == ["synthetic|duplicate"]


def test_qa_pending_is_not_claimable_and_requires_exactly_one_bound_result(tmp_path):
    with Store(tmp_path / "qa-pending.sqlite3") as store:
        run_id = store.create_run("qa-gate", "2", [
            {"task_key": "work", "kind": "policy_check", "depends_on": [], "input": {}}
        ])
        claim = store.claim_task("worker", run_id=run_id, task_key="work", lease_seconds=1)
        assert claim and store.finish_task("worker", claim["task_id"], claim["fence"], {"done": True})
        assert store.get_run(run_id)["status"] == "QA_PENDING"
        assert store.claim_task("late-worker", run_id=run_id) is None
        try:
            store.record_qa(run_id, "checker-v1", "PASS", {"run_id": "wrong-run"})
        except RuntimeError:
            pass
        else:
            raise AssertionError("QA must be bound to the actual run")
        # A bare run ID is not evidence and must leave the run QA_PENDING.
        try:
            store.record_qa(run_id, "checker-v1", "PASS", {"run_id": run_id})
        except RuntimeError:
            pass
        else:
            raise AssertionError("bare PASS must be rejected")
        assert store.get_run(run_id)["status"] == "QA_PENDING"
        assert store.record_qa(run_id, "checker-v1", "FAIL", {"run_id": run_id})
        assert store.get_run(run_id)["status"] == "BLOCKED"
        assert store.claim_task("late-worker", run_id=run_id) is None
        try:
            store.record_qa(run_id, "checker-v1", "PASS", {"run_id": run_id})
        except RuntimeError:
            pass
        else:
            raise AssertionError("duplicate QA must be rejected")


def test_any_failed_branch_is_terminal_and_blocks_remaining_claims(tmp_path):
    with Store(tmp_path / "failed-branch.sqlite3") as store:
        run_id = store.create_run("qa-gate", "3", [
            {"task_key": "left", "kind": "policy_check", "depends_on": [], "input": {}},
            {"task_key": "right", "kind": "policy_check", "depends_on": [], "input": {}},
        ])
        left = store.claim_task("worker-left", run_id=run_id, task_key="left", lease_seconds=1)
        right = store.claim_task("worker-right", run_id=run_id, task_key="right", lease_seconds=1)
        assert left and right
        assert store.finish_task("worker-left", left["task_id"], left["fence"], {}, status="FAILED",
                                 error={"reason": "branch failed"})
        assert store.get_run(run_id)["status"] == "FAILED"
        assert store.finish_task("worker-right", right["task_id"], right["fence"], {"done": True})
        assert store.get_run(run_id)["status"] == "FAILED"
        assert store.claim_task("late-worker", run_id=run_id) is None
        try:
            store.record_qa(run_id, "checker-v1", "PASS", {"run_id": run_id})
        except RuntimeError:
            pass
        else:
            raise AssertionError("failed runs must not accept QA")


def test_unknown_and_error_qa_both_block_run(tmp_path):
    for qa_status in ("UNKNOWN", "ERROR"):
        with Store(tmp_path / f"{qa_status}.sqlite3") as store:
            run_id = store.create_run("qa-gate", "4", [
                {"task_key": "work", "kind": "policy_check", "depends_on": [], "input": {}}
            ])
            claim = store.claim_task("worker", run_id=run_id, task_key="work", lease_seconds=1)
            assert claim and store.finish_task("worker", claim["task_id"], claim["fence"], {"done": True})
            store.record_qa(run_id, "checker-v1", qa_status, {"run_id": run_id, "status": qa_status})
            assert store.get_run(run_id)["status"] == "BLOCKED"
