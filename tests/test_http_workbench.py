import json
import http.client
import os
import shlex
import subprocess
import sys
from contextlib import contextmanager
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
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


def _raw_write(base, path, body, headers):
    """Use exact wire headers, including absence and duplicate headers."""
    port = urlsplit(base).port
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    payload = json.dumps(body).encode("utf-8")
    try:
        connection.putrequest("POST", path, skip_host=True)
        for key, value in headers:
            connection.putheader(key, value)
        connection.putheader("Content-Length", str(len(payload)))
        connection.endheaders(payload)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_write_host_origin_and_json_content_type_real_http(workbench):
    base, store = workbench
    host = urlsplit(base).netloc
    port = urlsplit(base).port
    target = store.get_target("http-reservation-faulty")
    payload = {"target_id": target["target_id"], "scenario": _default_scenario(target, "fault")}
    ct = ("Content-Type", "application/json")
    good_host = ("Host", host)
    good_origin = ("Origin", base)
    forbidden = [
        (403, [("Host", "example.invalid"), ct]),
        (403, [("Host", f"127.0.0.1:{port + 1 if port < 65535 else port - 1}"), ct]),
        (403, [("Host", f"user@{host}"), ct]),
        (403, [("Host", "127.0.0.1"), ct]),
        (403, [good_host, good_host, ct]),
        (403, [good_host, ("Origin", "null"), ct]),
        (403, [good_host, ("Origin", "https://example.invalid"), ct]),
        (403, [good_host, ("Origin", f"http://localhost:{port}"), ct]),
        (403, [good_host, ("Origin", f"http://127.0.0.1:{port + 1 if port < 65535 else port - 1}"), ct]),
        (403, [good_host, ("Origin", base + "/"), ct]),
        (403, [good_host, good_origin, good_origin, ct]),
        (403, [good_host, ("Sec-Fetch-Site", "cross-site"), ct]),
        (403, [good_host, good_origin, ("Sec-Fetch-Site", "same-site"), ct]),
        (415, [good_host, good_origin]),
        (415, [good_host, good_origin, ("Content-Type", "text/plain")]),
        (415, [good_host, good_origin, ("Content-Type", "application/x-www-form-urlencoded")]),
        (415, [good_host, good_origin, ("Content-Type", "application/json; charset=latin1")]),
        (415, [good_host, good_origin, ct, ct]),
    ]
    for expected, headers in forbidden:
        status, _ = _raw_write(base, "/api/agent-run", payload, headers)
        assert status == expected, (headers, status)
    assert store.history() == []
    # Browser same-origin, native JSON client and localhost alias are legal.
    for headers in [
        [good_host, good_origin, ("Sec-Fetch-Site", "same-origin"), ct],
        [good_host, ct],
        [("Host", f"localhost:{port}"), ("Origin", f"http://localhost:{port}"),
         ("Content-Type", 'application/json; charset="UTF-8"')],
    ]:
        status, result = _raw_write(base, "/api/agent-run", payload, headers)
        assert status == 200 and result["run"]["status"] == "VIOLATION"
    assert len(store.history()) == 3


def test_every_write_route_rejects_cross_origin_and_non_json_before_mutation(workbench):
    base, store = workbench
    host = urlsplit(base).netloc
    identity = "not-a-real-run"
    paths = ["/api/targets/import", "/api/targets", "/api/run", "/api/agent-run",
             f"/api/runs/{identity}/replay", f"/api/runs/{identity}/shrink",
             f"/api/runs/{identity}/export"]
    before_targets = store.targets()
    for path in paths:
        assert _raw_write(base, path, {}, [("Host", host), ("Origin", "https://example.invalid"),
                                             ("Content-Type", "application/json")])[0] == 403
        assert _raw_write(base, path, {}, [("Host", host), ("Origin", base),
                                             ("Content-Type", "text/plain")])[0] == 415
    assert store.history() == [] and store.targets() == before_targets


def test_builtin_ids_cannot_be_overwritten_by_custom_registration(workbench):
    base, store = workbench
    target = store.get_target("http-reservation-faulty")
    document = json.loads((Path(__file__).resolve().parents[1] / "samples" /
                           "reservation-tools-openapi.json").read_text(encoding="utf-8"))
    status, error = _request(base, "/api/targets/import", {
        "document": document, "target_id": target["target_id"], "name": "conflict",
        "base_url": target["base_url"],
    })
    assert status == 400 and "reserved" in error["error"]
    status, error = _request(base, "/api/targets", {"target": {**target, "name": "conflict"}})
    assert status == 400 and "reserved" in error["error"]
    assert _request(base, "/api/targets", {"target": target})[0] == 200
    assert store.get_target(target["target_id"]) == target


@contextmanager
def _running_workbench(db_path, service):
    store = V5Store(db_path)
    for mode in ("faulty", "normal"):
        store.save_target(_demo_target(service, mode))
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(store, service))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", store
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_restart_rebinds_only_builtin_history_and_exports_real_custom_replay(tmp_path):
    db = tmp_path / "restart.db"
    old = SyntheticReservationService()
    new = SyntheticReservationService()  # concurrently bound, so ports cannot match
    custom = SyntheticReservationService()
    assert len({old.base_url, new.base_url, custom.base_url}) == 3
    old_closed = False
    try:
        with _running_workbench(db, old) as (base, store):
            fault = store.get_target("http-reservation-faulty")
            normal = store.get_target("http-reservation-normal")
            original = {}
            for target, kind in [(fault, "fault"), (normal, "normal")]:
                status, result = _request(base, "/api/agent-run", {
                    "target_id": target["target_id"], "scenario": _default_scenario(target, kind)})
                assert status == 200
                original[kind] = result
            custom_target = {**_demo_target(custom, "normal"), "target_id": "http-custom-reservation",
                             "name": "Custom local controlled service"}
            status, _ = _request(base, "/api/targets", {"target": custom_target})
            assert status == 200
            status, custom_run = _request(base, "/api/run", {
                "target_id": custom_target["target_id"],
                "scenario": _default_scenario(custom_target, "normal")})
            assert status == 200 and custom_run["run"]["status"] == "PASSED"
        old.close()
        old_closed = True

        with _running_workbench(db, new) as (base, store):
            # The original record remains historical; the replay runs against current
            # built-in service, not the now-dead old port.
            for kind, mode, expected in [("fault", "faulty", "VIOLATION"), ("normal", "normal", "PASSED")]:
                old_id = original[kind]["run_id"]
                assert store.get_run(old_id)["scenario"]["initial_fixture"]["http_target"]["base_url"] == old.base_url + "/" + mode
                status, replayed = _request(base, f"/api/runs/{old_id}/replay", {})
                assert status == 200 and replayed["replay_matches"] is True
                assert replayed["run"]["status"] == expected
                assert replayed["scenario"]["initial_fixture"]["http_target"]["base_url"] == new.base_url + "/" + mode
                assert all(event["details"]["url"].startswith(new.base_url + "/")
                           for event in replayed["run"]["events"])
            status, reduced = _request(base, f"/api/runs/{original['fault']['run_id']}/shrink", {})
            assert status == 200 and reduced["replay_matches"] is True
            assert reduced["reduced_length"] == 3
            assert reduced["scenario"]["initial_fixture"]["http_target"]["base_url"] == new.base_url + "/faulty"
            status, exported = _request(base, f"/api/runs/{reduced['run_id']}/export", {})
            assert status == 200
            builtin_command = exported["package"]["reproduction_command"]
            assert "http_cli serve --port 8767" in builtin_command
            assert "--base-url http://127.0.0.1:8767/faulty" in builtin_command

            # Even if a custom registration is edited, historical execution uses
            # the original immutable contract and URL, never the current built-in.
            replacement = {**custom_target, "base_url": new.base_url + "/normal"}
            assert _request(base, "/api/targets", {"target": replacement})[0] == 200
            status, custom_replayed = _request(base, f"/api/runs/{custom_run['run_id']}/replay", {})
            assert status == 200 and custom_replayed["replay_matches"] is True
            assert custom_replayed["scenario"]["initial_fixture"]["http_target"]["base_url"] == custom.base_url + "/normal"
            assert all(event["details"]["url"].startswith(custom.base_url + "/")
                       for event in custom_replayed["run"]["events"])
            status, custom_export = _request(base, f"/api/runs/{custom_replayed['run_id']}/export", {})
            assert status == 200
            package = custom_export["package"]
            command = package["reproduction_command"]
            assert "http_cli serve" not in command and "--base-url" not in command
            assert package["scenario"]["initial_fixture"]["http_target"]["base_url"] == custom.base_url + "/normal"
            args = shlex.split(command)
            assert args[:5] == ["python", "-m", "agent_test_replay.http_cli", "replay", f"replay-{custom_replayed['run_id']}.json"]
            (tmp_path / args[-1]).write_text(json.dumps(package, ensure_ascii=False), encoding="utf-8")
            env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                   "PYTHONIOENCODING": "utf-8"}
            proc = subprocess.run([sys.executable, *args[1:]], cwd=tmp_path,
                                  env=env, capture_output=True, text=True, encoding="utf-8", timeout=15)
            assert proc.returncode == 0, proc.stderr
            assert json.loads(proc.stdout)["replay_matches"] is True
    finally:
        if not old_closed:
            old.close()
        new.close()
        custom.close()

def test_custom_export_command_reproduces_non_reservation_service(workbench, tmp_path):
    base, _ = workbench
    requests = []

    class PingHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            payload = b'{"message":"synthetic-ping"}'
            self.send_response(200 if self.path == "/custom/v1/ping" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), PingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        controlled_url = f"http://127.0.0.1:{server.server_port}/custom/v1"
        status, target = _request(base, "/api/targets/import", {
            "document": {"openapi": "3.0.3", "paths": {"/ping": {
                "get": {"operationId": "ping", "responses": {"200": {"description": "synthetic"}}}}}},
            "target_id": "http-custom-ping", "name": "Synthetic non-reservation target",
            "base_url": controlled_url})
        assert status == 201
        target["constraints"] = [{"constraint_id": "status-200", "kind": "http_status",
                                  "operation_id": "ping-1", "equals": 200}]
        assert _request(base, "/api/targets", {"target": target})[0] == 200
        scenario = {"scenario_id": "custom-ping", "seed": 1, "operations": [{
            "operation_id": "ping-1", "endpoint_id": "ping", "path_params": {},
            "query": {}, "body": None, "depends_on": [],
            "tool_call_id": "ping-call-1", "tool_name": "synthetic.ping"}]}
        status, run = _request(base, "/api/run", {"target_id": target["target_id"], "scenario": scenario})
        assert status == 200 and run["run"]["status"] == "PASSED"
        status, exported = _request(base, f"/api/runs/{run['run_id']}/export", {})
        assert status == 200
        package = exported["package"]
        args = shlex.split(package["reproduction_command"])
        assert args == ["python", "-m", "agent_test_replay.http_cli", "replay", f"replay-{run['run_id']}.json"]
        (tmp_path / args[-1]).write_text(json.dumps(package, ensure_ascii=False), encoding="utf-8")
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
               "PYTHONIOENCODING": "utf-8"}
        proc = subprocess.run([sys.executable, *args[1:]], cwd=tmp_path, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=15)
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout)["replay_matches"] and requests == ["/custom/v1/ping"] * 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
