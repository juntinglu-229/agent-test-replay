import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from agent_test_replay.http_cli import replay_package
from agent_test_replay.http_workbench import V5Store, _demo_target, _make_handler, _default_scenario
from agent_test_replay.reservation_service import SyntheticReservationService


def _request(base, path, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(base + path, data=data,
                      headers={"Content-Type": "application/json"} if data is not None else {})
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


@pytest.fixture
def workbench(tmp_path):
    service = SyntheticReservationService()
    store = V5Store(tmp_path / "isolated.db")
    store.save_target(_demo_target(service, "faulty"))
    store.save_target(_demo_target(service, "normal"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(store, service))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", store
    finally:
        server.shutdown()
        server.server_close()
        service.close()
        thread.join(timeout=2)


def test_workbench_http_flow_persists_fault_replay_shrink_and_export(workbench):
    base, store = workbench
    target = store.get_target("http-reservation-faulty")
    status, sample = _request(base, f"/api/sample/fault?target_id={target['target_id']}")
    assert status == 200 and len(sample["operations"]) == 4
    sample = _default_scenario(target, "fault")
    status, result = _request(base, "/api/agent-run", {"target_id": target["target_id"], "scenario": sample})
    assert status == 200
    assert result["kind"] == "agent"
    assert result["run"]["status"] == "VIOLATION"
    assert [event["details"]["tool_call_id"] for event in result["run"]["events"]
            if event["details"].get("tool_name") == "inventory.reserve"] == ["call-reserve-1"] * 2
    assert result["diagnosis"]["root_cause"] == "UNKNOWN"
    assert all(item["evidence_event_ids"] for item in result["diagnosis"]["classification"])

    status, replayed = _request(base, f"/api/runs/{result['run_id']}/replay", {})
    assert status == 200 and replayed["run_id"] != result["run_id"]
    assert replayed["run"]["status"] == result["run"]["status"]
    assert replayed["run"]["fingerprint"] == result["run"]["fingerprint"]
    assert replayed["replay_matches"] is True

    status, reduced = _request(base, f"/api/runs/{result['run_id']}/shrink", {})
    assert status == 200 and reduced["replay_matches"] is True
    assert reduced["original_length"] == 4
    assert reduced["reduced_length"] == 3
    assert reduced["http_diff"]["removed_calls"]

    status, exported = _request(base, f"/api/runs/{reduced['run_id']}/export", {})
    assert status == 200
    assert exported["package"]["expected_status"] == "VIOLATION"
    assert "http_cli replay" in exported["package"]["reproduction_command"]
    package_path = store.path.parent / "replay-package.json"
    package_path.write_text(json.dumps(exported["package"], ensure_ascii=False), encoding="utf-8")
    cli_result = replay_package(package_path, target["base_url"])
    assert cli_result["replay_matches"] is True
    assert len(store.history()) == 3


def test_workbench_rejects_external_openapi_and_malformed_body(workbench):
    base, _ = workbench
    document = {"openapi": "3.0.3", "paths": {"/x": {"get": {"responses": {"200": {"description": "ok"}}}}}}
    status, error = _request(base, "/api/targets/import", {
        "document": document, "target_id": "http-external", "name": "external",
        "base_url": "http://example.com:80",
    })
    assert status == 400 and "loopback" in error["error"]
    malformed = Request(base + "/api/run", data=b"\xff", headers={"Content-Type": "application/json"})
    with pytest.raises(HTTPError) as raised:
        build_opener(ProxyHandler({})).open(malformed, timeout=3)
    assert raised.value.code == 400


def test_workbench_imports_local_openapi_and_runs_a_generic_http_operation(workbench):
    base, store = workbench
    source = Path(__file__).resolve().parents[1] / "samples" / "reservation-tools-openapi.json"
    document = json.loads(source.read_text(encoding="utf-8"))
    normal_target = store.get_target("http-reservation-normal")
    status, imported = _request(base, "/api/targets/import", {
        "document": document, "target_id": "http-imported-local", "name": "Imported local OpenAPI",
        "base_url": normal_target["base_url"],
    })
    assert status == 201
    imported["run_scope_header"] = "X-ATR-Run-Scope"
    imported["tool_call_id_header"] = "X-Agent-Tool-Call-ID"
    status, saved = _request(base, "/api/targets", {"target": imported})
    assert status == 200 and saved["target_id"] == "http-imported-local"
    scenario = {
        "scenario_id": "imported-read",
        "seed": 17,
        "operations": [{
            "operation_id": "inventory-check", "endpoint_id": "inventory-read",
            "path_params": {"sku": "synthetic-slot"}, "query": {}, "body": None,
            "depends_on": [], "tool_call_id": "call-imported-check", "tool_name": "inventory.check",
        }],
    }
    status, run = _request(base, "/api/run", {"target_id": imported["target_id"], "scenario": scenario})
    assert status == 200 and run["run"]["status"] == "PASSED"
    assert run["run"]["events"][0]["details"]["tool_call_id"] == "call-imported-check"

