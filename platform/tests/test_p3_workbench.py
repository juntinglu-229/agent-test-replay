import threading
import time

import httpx

from agent_reliability_poc.p3_workbench import create_server


def config(**changes):
    value = {"schema_version": 1, "name": "Workbench fault", "mode": "faulty", "capacity": 1,
             "quantity": 1, "invariants": ["capacity_not_exceeded", "retry_is_idempotent"]}
    value.update(changes)
    return value


def test_workbench_rejects_unsafe_config_and_deduplicates_by_hash(tmp_path):
    server = create_server(tmp_path / "p3-data", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with httpx.Client(base_url=base, trust_env=False, timeout=3) as client:
            assert client.get("/health").json()["status"] == "ok"
            bad = config(url="http://127.0.0.1:8890")
            response = client.post("/api/jobs", headers={"Origin": base},
                                   json={"request_id": "p3request00000001", "scenario": bad})
            assert response.status_code == 400
            assert response.json()["error"] == "scenario_fields_invalid"
            denied = client.post("/api/jobs", headers={"Origin": "http://attacker.invalid"},
                                 json={"request_id": "p3request00000001", "scenario": config()})
            assert denied.status_code == 403
            request_id = "p3request00000001"
            first = client.post("/api/jobs", headers={"Origin": base},
                                json={"request_id": request_id, "scenario": config()})
            assert first.status_code == 201
            duplicate = client.post("/api/jobs", headers={"Origin": base},
                                    json={"request_id": request_id, "scenario": config()})
            assert duplicate.status_code == 200 and duplicate.json()["id"] == first.json()["id"]
            changed = client.post("/api/jobs", headers={"Origin": base},
                                  json={"request_id": request_id, "scenario": config(name="different")})
            assert changed.status_code == 409
            job_id = first.json()["id"]
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                job = client.get(f"/api/jobs/{job_id}").json()
                if job["state"] in {"SUCCEEDED", "BLOCKED", "ERROR", "INTERRUPTED"}:
                    break
                time.sleep(0.1)
            assert job["state"] == "BLOCKED"
            assert job["qa_status"] == "FAIL" and job["booked"] == 2
            evidence = client.get(f"/api/jobs/{job_id}/evidence").json()
            assert evidence["run_id"] == job["run_id"]
            assert evidence["scenario_sha256"] == first.json()["scenario_sha256"]
            assert evidence["qa"]["checks"]["actual_run_evidence"]["qa_status"] == "FAIL"
            assert len(client.get("/api/jobs").json()["jobs"]) == 1
    finally:
        server.shutdown()
        server.server_close()
        server.jobs.close()
        thread.join(timeout=5)
