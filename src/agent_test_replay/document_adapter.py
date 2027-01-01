"""REST document adapter with independently checked version contract."""

import json
from datetime import datetime, timezone
from typing import Any, Mapping
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from .core import EventRecord, Operation, Scenario, TraceStep
from .document_service import DocumentServer


class DocumentAdapter:
    target_id = "document-rest"
    version = "1"
    constraints = ("DOCUMENT_CONTRACT",)

    def __init__(self) -> None:
        self.server: DocumentServer | None = None
        self._events: list[EventRecord] = []
        self._http = build_opener(ProxyHandler({}))

    def validate(self, scenario: Scenario) -> None:
        if scenario.constraint_version != "1" or scenario.constraint_ids != self.constraints:
            raise ValueError("unsupported document constraint version")
        if scenario.initial_fixture != {}:
            raise ValueError("document fixture must be empty")
        if scenario.faults not in ({}, {"allow_stale_write": True}):
            raise ValueError("unsupported document fault")
        if bool(scenario.faults) != (scenario.adapter_version == "1-fault-stale-write"):
            raise ValueError("document fault and adapter version mismatch")
        fields = {
            "create_document": {"text"},
            "create_invalid_document": {"text"},
            "read_document": {"document_ref", "expected_status"},
            "update_document": {"document_ref", "text", "expected_version"},
            "delete_document": {"document_ref"},
        }
        created: set[str] = set()
        for op in scenario.operations:
            if op.kind not in fields or set(op.payload) != fields[op.kind]:
                raise ValueError(f"invalid document operation: {op.operation_id}")
            p = op.payload
            if op.kind == "create_document":
                if type(p["text"]) is not str or not p["text"]:
                    raise ValueError("invalid document text")
                created.add(op.operation_id)
            elif op.kind == "create_invalid_document":
                if p["text"] != "":
                    raise ValueError("invalid-create case requires empty text")
            else:
                if type(p["document_ref"]) is not str or p["document_ref"] not in created:
                    raise ValueError("document reference must point to a previous create")
                if op.kind == "read_document" and p["expected_status"] not in (200, 404):
                    raise ValueError("invalid expected read status")
                if op.kind == "update_document" and (type(p["text"]) is not str or not p["text"]
                    or type(p["expected_version"]) is not int or p["expected_version"] < 1):
                    raise ValueError("invalid document update")

    def prepare(self, fixture: Mapping[str, Any]) -> None:
        if self.server is not None:
            raise RuntimeError("adapter already used")
        self.server = DocumentServer(self.version == "1-fault-stale-write")
        self.server.start()

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        if self.server is None:
            raise RuntimeError("document server not started")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(self.server.base_url + path, data=data, method=method,
                          headers={"Content-Type": "application/json"})
        try:
            with self._http.open(request, timeout=3) as response:
                return response.status, json.loads(response.read() or b"{}")
        except HTTPError as response:
            return response.code, json.loads(response.read() or b"{}")

    def execute(self, operation: Operation, results: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any]:
        p = operation.payload
        doc_id = None if operation.kind in ("create_document", "create_invalid_document") else results[p["document_ref"]]["entity_id"]
        pre_version = None
        if operation.kind == "create_document":
            status, body = self._request("POST", "/documents", {"text": p["text"]})
            doc_id = body.get("id")
        elif operation.kind == "create_invalid_document":
            status, body = self._request("POST", "/documents", {"text": p["text"]})
        elif operation.kind == "read_document":
            status, body = self._request("GET", f"/documents/{doc_id}")
        elif operation.kind == "update_document":
            _, before = self._request("GET", f"/documents/{doc_id}")
            pre_version = before.get("version")
            status, body = self._request("PUT", f"/documents/{doc_id}",
                                         {"text": p["text"], "expected_version": p["expected_version"]})
        elif operation.kind == "delete_document":
            status, body = self._request("DELETE", f"/documents/{doc_id}")
        else:
            raise ValueError("unknown document operation")
        now = datetime.now(timezone.utc).isoformat()
        self._events.append(EventRecord(str(uuid4()), operation.operation_id, operation.kind, now, now,
                                        str(status), {"document_id": doc_id, "body": body,
                                                      "expected_version": p.get("expected_version"),
                                                      "pre_version": pre_version,
                                                      "expected_status": p.get("expected_status")}))
        return {"entity_id": doc_id, "status_code": status, "body": body}

    def events(self) -> tuple[EventRecord, ...]:
        return tuple(self._events)

    def snapshot(self) -> Mapping[str, Any]:
        _, body = self._request("GET", "/__state")
        return body

    def check(self, constraint_ids: tuple[str, ...]) -> tuple[str, ...]:
        if constraint_ids != self.constraints:
            raise ValueError("unsupported document constraints")
        violations = []
        for event in self._events:
            details = event.details
            if event.kind == "update_document" and details["pre_version"] != details["expected_version"] and event.outcome == "200":
                violations.append(f"STALE_WRITE_ACCEPTED:{details['document_id']}")
            if event.kind == "read_document" and int(event.outcome) != details["expected_status"]:
                violations.append(f"READ_STATUS:{details['document_id']}")
            if event.kind == "create_invalid_document" and event.outcome != "400":
                violations.append("INVALID_CREATE_STATUS:none")
        return tuple(violations)

    def fingerprint(self, scenario: Scenario, steps: tuple[TraceStep, ...],
                    violations: tuple[str, ...]) -> tuple[str, ...]:
        created = {step.result.get("entity_id"): step.operation_id for step in steps
                   if step.kind == "create_document" and step.outcome == "OK"}
        result = []
        for violation in violations:
            kind, _, doc_id = violation.partition(":")
            trigger = next((event.trace_id for event in self._events
                            if event.details["document_id"] == doc_id
                            and ((kind == "STALE_WRITE_ACCEPTED" and event.kind == "update_document"
                                  and event.details["pre_version"] != event.details["expected_version"] and event.outcome == "200")
                                 or (kind == "READ_STATUS" and event.kind == "read_document"
                                     and int(event.outcome) != event.details["expected_status"])
                                 or (kind == "INVALID_CREATE_STATUS" and event.kind == "create_invalid_document"
                                     and event.outcome != "400"))), "unknown")
            result.append(f"{kind}|{created.get(doc_id, 'unmapped')}|{trigger}")
        return tuple(sorted(result))

    def close(self) -> None:
        if self.server is not None:
            self.server.close()
            self.server = None


class StaleWriteDocumentAdapter(DocumentAdapter):
    version = "1-fault-stale-write"
