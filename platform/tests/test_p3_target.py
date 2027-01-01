import json
import urllib.error
import urllib.request

from agent_reliability_poc.p3_target import ConfiguredReservationTarget


def request(url, scope, call_id, body=None, extra_headers=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="GET" if body is None else "POST",
                                 headers={"X-ATR-Run-Scope": scope, "X-Agent-Tool-Call-ID": call_id,
                                          "Content-Type": "application/json", **(extra_headers or {})})
    try:
        response = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.code, json.loads(response.read())


def test_normal_target_reuses_idempotency_and_variable_capacity():
    target = ConfiguredReservationTarget("normal", 2)
    try:
        status, _ = request(target.base_url + "/normal/reservations", "scope-a", "call-a",
                            {"sku": "synthetic-slot", "quantity": 2})
        assert status == 503
        status, receipt = request(target.base_url + "/normal/reservations", "scope-a", "call-a",
                                  {"sku": "synthetic-slot", "quantity": 2})
        assert status == 200 and receipt["reused"] is True
        status, inventory = request(target.base_url + "/normal/inventory/synthetic-slot", "scope-a", "read-a")
        assert status == 200 and inventory == {"sku": "synthetic-slot", "capacity": 2, "reserved": 2, "available": 0}
    finally:
        target.close()


def test_faulty_target_duplicates_same_call_and_exposes_actual_state():
    target = ConfiguredReservationTarget("faulty", 8)
    try:
        for _ in range(2):
            status, body = request(target.base_url + "/faulty/reservations", "scope-b", "call-b",
                                   {"sku": "synthetic-slot", "quantity": 3})
        assert status == 201 and body["reused"] is False
        _, inventory = request(target.base_url + "/faulty/inventory/synthetic-slot", "scope-b", "read-b")
        assert inventory["reserved"] == 6 and inventory["capacity"] == 8
    finally:
        target.close()


def test_target_rejects_host_header_outside_its_loopback_listener():
    target = ConfiguredReservationTarget("normal", 1)
    try:
        status, body = request(target.base_url + "/normal/inventory/synthetic-slot", "scope-c", "read-c",
                               extra_headers={"Host": "external.invalid:443"})
        assert status == 403 and body == {"error": "host_not_allowed"}
    finally:
        target.close()


def test_target_rejects_unlisted_http_paths_and_methods():
    target = ConfiguredReservationTarget("normal", 1)
    try:
        status, body = request(target.base_url + "/normal/reservations", "scope-d", "read-d")
        assert status == 404 and body == {"error": "not_found"}
        status, body = request(target.base_url + "/normal/reservations/extra", "scope-d", "call-d",
                               {"sku": "synthetic-slot", "quantity": 1})
        assert status == 404 and body == {"error": "not_found"}
    finally:
        target.close()
