"""Safe local HTTP target adapter and offline OpenAPI normalizer."""

import json
import ipaddress
import math
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Mapping
from uuid import uuid4

from .core import EventRecord, Operation, Scenario, TraceStep, UnableToDetermine
from .safe_log import redact


HTTP_ADAPTER_VERSION = "http-contract-v1"
MAX_SPEC_BYTES = 2 * 1024 * 1024
MAX_BODY_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
MAX_ENDPOINTS = 64
MAX_OPERATIONS = 30
MAX_TIMEOUT_SECONDS = 5.0
ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
SAFE_HEADERS = {"accept", "content-type", "x-agent-tool-call-id", "x-atr-run-scope"}
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
TOOL_CALL_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")


def _validate_parameter_value(value: Any, label: str) -> None:
    if type(value) is dict and set(value) == {"$from"}:
        return
    if type(value) is str:
        if len(value) > 512 or any(ord(character) < 32 for character in value):
            raise ValueError(f"{label} must be at most 512 printable characters")
        return
    if type(value) in {int, bool}:
        return
    if type(value) is float and math.isfinite(value):
        return
    raise ValueError(f"{label} must resolve to a scalar value")


def validate_loopback_base_url(value: str) -> urllib.parse.SplitResult:
    if not isinstance(value, str) or len(value) > 512:
        raise ValueError("base URL must be a short local HTTP URL")
    parsed = urllib.parse.urlsplit(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("invalid loopback port") from exc
    if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or port is None or not 1 <= port <= 65535 or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        raise ValueError("target must use an explicit localhost/127.0.0.1 loopback HTTP URL")
    if parsed.hostname == "localhost":
        try:
            addresses = socket.getaddrinfo("localhost", port, type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(item[4][0].split("%", 1)[0]).is_loopback
                                    for item in addresses):
                raise ValueError("localhost did not resolve exclusively to loopback addresses")
        except OSError as exc:
            raise ValueError("localhost resolution failed") from exc
    path = urllib.parse.unquote(parsed.path)
    if "\\" in path or any(part in {".", ".."} for part in path.split("/")):
        raise ValueError("loopback base path is not allowed")
    return parsed


def _reject_refs(value: Any) -> None:
    if isinstance(value, dict):
        if "$ref" in value:
            raise ValueError("OpenAPI $ref resolution is disabled; use a self-contained document")
        for nested in value.values():
            _reject_refs(nested)
    elif isinstance(value, list):
        for nested in value:
            _reject_refs(nested)


def _example_body(request_body: Any) -> tuple[bool, Any]:
    if not isinstance(request_body, dict):
        return False, None
    content = request_body.get("content", {})
    media = content.get("application/json", {}) if isinstance(content, dict) else {}
    if not isinstance(media, dict):
        return bool(request_body.get("required")), None
    if "example" in media:
        return bool(request_body.get("required")), media["example"]
    examples = media.get("examples")
    if isinstance(examples, dict) and examples:
        first = next(iter(examples.values()))
        if isinstance(first, dict) and "value" in first:
            return bool(request_body.get("required")), first["value"]
    return bool(request_body.get("required")), None


def import_openapi(document: dict | str | bytes, target_id: str, name: str,
                   base_url: str) -> dict:
    """Import OpenAPI JSON only; never fetch server URLs or external references."""
    if isinstance(document, bytes):
        if len(document) > MAX_SPEC_BYTES:
            raise ValueError("OpenAPI document exceeds 2 MiB")
        document = document.decode("utf-8")
    if isinstance(document, str):
        if len(document.encode("utf-8")) > MAX_SPEC_BYTES:
            raise ValueError("OpenAPI document exceeds 2 MiB")
        document = json.loads(document)
    if not isinstance(document, dict) or not str(document.get("openapi", "")).startswith("3."):
        raise ValueError("only OpenAPI 3.x JSON documents are supported")
    _reject_refs(document)
    components = document.get("components", {})
    if document.get("security") or (isinstance(components, dict) and components.get("securitySchemes")):
        raise ValueError("OpenAPI authentication schemes are not accepted")
    validate_loopback_base_url(base_url)
    paths = document.get("paths")
    if not isinstance(paths, dict) or len(paths) > MAX_ENDPOINTS:
        raise ValueError("OpenAPI paths are missing or exceed endpoint limit")
    endpoints = []
    for path, path_item in paths.items():
        if not isinstance(path, str) or not isinstance(path_item, dict):
            raise ValueError("invalid OpenAPI path item")
        path_parameters = path_item.get("parameters", [])
        for method, operation in path_item.items():
            method = method.upper()
            if method not in ALLOWED_METHODS:
                continue
            if not isinstance(operation, dict) or operation.get("security"):
                raise ValueError("invalid OpenAPI operation or authentication requirement")
            parameters = list(path_parameters) + list(operation.get("parameters", []))
            path_params, query_params = [], []
            for parameter in parameters:
                if not isinstance(parameter, dict):
                    raise ValueError("invalid OpenAPI parameter")
                location, parameter_name = parameter.get("in"), parameter.get("name")
                if location == "header":
                    raise ValueError("user-provided HTTP header parameters are not accepted")
                if location == "path" and isinstance(parameter_name, str):
                    path_params.append(parameter_name)
                elif location == "query" and isinstance(parameter_name, str):
                    query_params.append(parameter_name)
                elif location not in {"path", "query"}:
                    raise ValueError("only path and query OpenAPI parameters are supported")
            required_path = set(re.findall(r"\{([^{}]+)\}", path))
            if required_path != set(path_params):
                raise ValueError("OpenAPI path parameters must be declared explicitly")
            response_codes = operation.get("responses", {})
            successful = sorted(int(code) for code in response_codes
                                if str(code).isdigit() and 200 <= int(code) < 300)
            required_body, example_body = _example_body(operation.get("requestBody"))
            raw_id = operation.get("operationId")
            endpoint_id = raw_id if isinstance(raw_id, str) and ID_PATTERN.fullmatch(raw_id) else None
            endpoint_id = endpoint_id or f"{method.lower()}-{len(endpoints) + 1}"
            endpoints.append({
                "endpoint_id": endpoint_id,
                "method": method,
                "path": path,
                "path_params": sorted(path_params),
                "query_params": sorted(query_params),
                "expected_status": successful[0] if successful else 200,
                "body_required": required_body,
                "body_example": example_body,
            })
            if len(endpoints) > MAX_ENDPOINTS:
                raise ValueError("OpenAPI endpoint limit exceeded")
    target = {
        "target_id": target_id,
        "name": name,
        "base_url": base_url.rstrip("/"),
        "timeout_seconds": 2.0,
        "endpoints": endpoints,
        "constraints": [],
        "tool_call_id_header": None,
        "run_scope_header": None,
    }
    validate_target_spec(target)
    return target


def validate_target_spec(target: Any) -> dict:
    if type(target) is not dict:
        raise ValueError("target definition must be an object")
    expected = {"target_id", "name", "base_url", "timeout_seconds", "endpoints", "constraints",
                "tool_call_id_header", "run_scope_header"}
    if set(target) != expected:
        raise ValueError("target definition fields do not match the supported schema")
    if redact(target) != target:
        raise ValueError("credential-like target fields or bearer values are not accepted or stored")
    if not isinstance(target["target_id"], str) or not ID_PATTERN.fullmatch(target["target_id"]):
        raise ValueError("invalid target ID")
    if not isinstance(target["name"], str) or not target["name"] or len(target["name"]) > 120:
        raise ValueError("invalid target name")
    validate_loopback_base_url(target["base_url"])
    timeout = target["timeout_seconds"]
    if type(timeout) not in (int, float) or not 0.1 <= timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError("timeout must be between 0.1 and 5 seconds")
    endpoints = target["endpoints"]
    if not isinstance(endpoints, list) or not 1 <= len(endpoints) <= MAX_ENDPOINTS:
        raise ValueError("target must declare 1 to 64 endpoints")
    endpoint_ids = set()
    for endpoint in endpoints:
        fields = {"endpoint_id", "method", "path", "path_params", "query_params",
                  "expected_status", "body_required", "body_example"}
        if type(endpoint) is not dict or set(endpoint) != fields:
            raise ValueError("invalid endpoint definition fields")
        if not isinstance(endpoint["endpoint_id"], str) or not ID_PATTERN.fullmatch(endpoint["endpoint_id"]):
            raise ValueError("invalid endpoint ID")
        if endpoint["endpoint_id"] in endpoint_ids:
            raise ValueError("duplicate endpoint ID")
        endpoint_ids.add(endpoint["endpoint_id"])
        if endpoint["method"] not in ALLOWED_METHODS:
            raise ValueError("HTTP method is not allowed")
        path = endpoint["path"]
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or "\\" in path:
            raise ValueError("endpoint path must be an origin-relative path")
        parsed_path = urllib.parse.urlsplit(path)
        if parsed_path.scheme or parsed_path.netloc or parsed_path.query or parsed_path.fragment:
            raise ValueError("endpoint path cannot select another authority")
        if any(part in {".", ".."} for part in urllib.parse.unquote(path).split("/")):
            raise ValueError("endpoint path traversal is not allowed")
        names = set(re.findall(r"\{([^{}]+)\}", path))
        if names != set(endpoint["path_params"]):
            raise ValueError("path parameter declarations do not match the route")
        if any(re.search(r"api[_-]?key|token|password|secret|authorization|cookie", value, re.I)
               for value in endpoint["path_params"] + endpoint["query_params"]):
            raise ValueError("credential-like query or path parameters are not accepted")
        if not all(isinstance(value, str) and ID_PATTERN.fullmatch(value)
                   for value in endpoint["path_params"] + endpoint["query_params"]):
            raise ValueError("invalid endpoint parameter name")
        if type(endpoint["expected_status"]) is not int or not 100 <= endpoint["expected_status"] <= 599:
            raise ValueError("invalid expected HTTP status")
        if type(endpoint["body_required"]) is not bool:
            raise ValueError("body_required must be boolean")
        if len(json.dumps(endpoint["body_example"], ensure_ascii=False).encode("utf-8")) > MAX_BODY_BYTES:
            raise ValueError("endpoint example body is too large")
    for header_field in ("tool_call_id_header", "run_scope_header"):
        header = target[header_field]
        if header is not None and (not isinstance(header, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", header)
                                   or header.lower() not in SAFE_HEADERS):
            raise ValueError("only non-secret trace headers are allowed")
    constraints = target["constraints"]
    if not isinstance(constraints, list) or len(constraints) > 64:
        raise ValueError("constraints must be a list of at most 64 rules")
    seen_constraints = set()
    for constraint in constraints:
        if type(constraint) is not dict:
            raise ValueError("constraint must be an object")
        kind = constraint.get("kind")
        if kind == "http_status":
            required = {"constraint_id", "kind", "operation_id", "equals"}
        elif kind == "json_equals":
            required = {"constraint_id", "kind", "operation_id", "pointer", "equals"}
        elif kind == "json_differs":
            required = {"constraint_id", "kind", "left_operation_id", "right_operation_id", "pointer"}
        else:
            raise ValueError("unsupported constraint kind")
        if set(constraint) != required:
            raise ValueError("constraint fields do not match the supported schema")
        identity = constraint["constraint_id"]
        if not isinstance(identity, str) or not ID_PATTERN.fullmatch(identity) or identity in seen_constraints:
            raise ValueError("constraint IDs must be unique slugs")
        seen_constraints.add(identity)
        if kind == "http_status" and (type(constraint["equals"]) is not int
                                       or not 100 <= constraint["equals"] <= 599):
            raise ValueError("http_status equals must be an HTTP status integer")
        if kind in {"json_equals", "json_differs"} and (
                not isinstance(constraint["pointer"], str)
                or (constraint["pointer"] and not constraint["pointer"].startswith("/"))):
            raise ValueError("JSON pointer must be empty or start with slash")
    return target


def _template_references(value: Any) -> set[str]:
    references = set()
    if isinstance(value, dict):
        if "$from" in value:
            if set(value) != {"$from"} or type(value["$from"]) is not dict \
                    or set(value["$from"]) != {"operation_id", "pointer"}:
                raise ValueError("invalid JSON response reference")
            reference = value["$from"]
            if not isinstance(reference["operation_id"], str) or not isinstance(reference["pointer"], str):
                raise ValueError("invalid JSON response reference values")
            references.add(reference["operation_id"])
        else:
            for nested in value.values():
                references.update(_template_references(nested))
    elif isinstance(value, list):
        for nested in value:
            references.update(_template_references(nested))
    return references


def _json_pointer(value: Any, pointer: str) -> Any:
    if pointer == "":
        return value
    current = value
    for raw in pointer[1:].split("/"):
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise KeyError(part)
    return current


def _resolve_template(value: Any, results: Mapping[str, Mapping[str, Any]]) -> Any:
    if isinstance(value, dict) and set(value) == {"$from"}:
        reference = value["$from"]
        source = results[reference["operation_id"]]["body"]
        return _json_pointer(source, reference["pointer"])
    if isinstance(value, dict):
        return {key: _resolve_template(nested, results) for key, nested in value.items()}
    if isinstance(value, list):
        return [_resolve_template(nested, results) for nested in value]
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class HTTPContractAdapter:
    version = HTTP_ADAPTER_VERSION
    constraints = ()

    def __init__(self, target_id: str):
        self.target_id = target_id
        self._target: dict | None = None
        self._events: list[EventRecord] = []
        self._run_scope = str(uuid4())
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def validate(self, scenario: Scenario) -> None:
        if scenario.constraint_version != "1" or scenario.target_id != self.target_id:
            raise ValueError("unsupported HTTP target or constraint version")
        fixture = scenario.initial_fixture
        if set(fixture) != {"http_target"}:
            raise ValueError("HTTP scenario must embed one target definition")
        self._target = validate_target_spec(fixture["http_target"])
        if self._target["target_id"] != scenario.target_id:
            raise ValueError("scenario target ID does not match embedded target")
        expected_constraints = tuple(item["constraint_id"] for item in self._target["constraints"])
        if tuple(scenario.constraint_ids) != expected_constraints:
            raise ValueError("scenario constraint IDs do not match target definition")
        endpoint_by_id = {item["endpoint_id"]: item for item in self._target["endpoints"]}
        operation_ids = [operation.operation_id for operation in scenario.operations]
        if len(operation_ids) > MAX_OPERATIONS:
            raise ValueError("HTTP scenario exceeds 30 operations")
        if len(operation_ids) != len(set(operation_ids)):
            raise ValueError("HTTP operation IDs must be unique")
        previous = set()
        for operation in scenario.operations:
            if operation.kind != "http_request" or set(operation.payload) != {
                    "endpoint_id", "path_params", "query", "body", "depends_on",
                    "tool_call_id", "tool_name"}:
                raise ValueError("invalid HTTP operation kind or payload")
            payload = operation.payload
            if not ID_PATTERN.fullmatch(operation.operation_id):
                raise ValueError("HTTP operation IDs must be short slugs")
            endpoint = endpoint_by_id.get(payload["endpoint_id"])
            if endpoint is None:
                raise ValueError("unknown HTTP endpoint ID")
            if type(payload["path_params"]) is not dict or set(payload["path_params"]) != set(endpoint["path_params"]):
                raise ValueError("HTTP path parameter values do not match endpoint")
            if type(payload["query"]) is not dict or not set(payload["query"]) <= set(endpoint["query_params"]):
                raise ValueError("HTTP query parameters are not declared")
            for value in payload["path_params"].values():
                _validate_parameter_value(value, "path parameter")
            for value in payload["query"].values():
                _validate_parameter_value(value, "query parameter")
            if endpoint["body_required"] and payload["body"] is None:
                raise ValueError("endpoint requires a request body")
            request_size = len(json.dumps(payload["body"], ensure_ascii=False).encode("utf-8"))
            if request_size > MAX_BODY_BYTES:
                raise ValueError("HTTP request body exceeds 64 KiB")
            if redact(payload) != payload:
                raise ValueError("credential-like operation fields or bearer values are not accepted or stored")
            declared_dependencies = payload["depends_on"]
            if type(declared_dependencies) is not list or any(not isinstance(item, str) for item in declared_dependencies):
                raise ValueError("depends_on must be a list of operation IDs")
            if any(item not in previous for item in declared_dependencies):
                raise ValueError("HTTP operation dependency must point to a prior operation")
            references = _template_references((payload["path_params"], payload["query"], payload["body"]))
            if not references <= previous or not references <= set(declared_dependencies):
                raise ValueError("JSON response references must be prior and explicitly declared dependencies")
            tool_call_id, tool_name = payload["tool_call_id"], payload["tool_name"]
            if tool_call_id is not None and (not isinstance(tool_call_id, str)
                                             or not TOOL_CALL_ID_PATTERN.fullmatch(tool_call_id)):
                raise ValueError("tool_call_id must be a short string or null")
            if tool_name is not None and (not isinstance(tool_name, str) or len(tool_name) > 120
                                          or any(ord(character) < 32 for character in tool_name)):
                raise ValueError("tool_name must be a short string or null")
            previous.add(operation.operation_id)
        for constraint in self._target["constraints"]:
            referenced = {constraint.get("operation_id"), constraint.get("left_operation_id"),
                          constraint.get("right_operation_id")} - {None}
            if not referenced <= set(operation_ids):
                raise ValueError("constraint references an unknown operation")

    def prepare(self, fixture: Mapping[str, Any]) -> None:
        return None

    def _url(self, endpoint: dict, path_params: dict, query: dict) -> str:
        assert self._target is not None
        base = validate_loopback_base_url(self._target["base_url"])
        rendered = endpoint["path"]
        for name in endpoint["path_params"]:
            value = path_params[name]
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                raise ValueError("path parameter must resolve to a scalar")
            rendered = rendered.replace("{" + name + "}", urllib.parse.quote(str(value), safe="-._~"))
        if "{" in rendered or "}" in rendered:
            raise ValueError("unresolved path template")
        base_path = base.path.rstrip("/")
        path = (base_path + "/" + rendered.lstrip("/")) or "/"
        if any(part in {".", ".."} for part in urllib.parse.unquote(path).split("/")):
            raise ValueError("resolved path traversal is not allowed")
        if query:
            path += "?" + urllib.parse.urlencode(query, doseq=False)
        resolved = urllib.parse.urlsplit(base.scheme + "://" + base.netloc + path)
        validate_loopback_base_url(urllib.parse.urlunsplit((resolved.scheme, resolved.netloc,
                                                            resolved.path, "", "")))
        if resolved.scheme != base.scheme or resolved.hostname != base.hostname or resolved.port != base.port:
            raise ValueError("resolved request authority changed")
        if base_path and not (resolved.path == base_path or resolved.path.startswith(base_path + "/")):
            raise ValueError("resolved request escaped selected base path")
        result = urllib.parse.urlunsplit(resolved)
        if len(result) > 2048:
            raise ValueError("resolved HTTP URL exceeds 2048 characters")
        return result

    def execute(self, operation: Operation, results: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any]:
        assert self._target is not None
        payload = operation.payload
        endpoint = next(item for item in self._target["endpoints"]
                        if item["endpoint_id"] == payload["endpoint_id"])
        path_params = _resolve_template(payload["path_params"], results)
        query = _resolve_template(payload["query"], results)
        body = _resolve_template(payload["body"], results)
        url = self._url(endpoint, path_params, query)
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        if data is not None and len(data) > MAX_BODY_BYTES:
            raise ValueError("resolved HTTP request body exceeds 64 KiB")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        tool_header = self._target["tool_call_id_header"]
        if tool_header and payload["tool_call_id"]:
            headers[tool_header] = payload["tool_call_id"]
        scope_header = self._target["run_scope_header"]
        if scope_header:
            headers[scope_header] = self._run_scope
        request = urllib.request.Request(url, data=data, method=endpoint["method"], headers=headers)
        started = datetime.now(timezone.utc).isoformat()
        try:
            with self._opener.open(request, timeout=self._target["timeout_seconds"]) as response:
                status = response.status
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as response:
            status = response.code
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        except Exception as exc:
            event = EventRecord(str(uuid4()), operation.operation_id, endpoint["method"], started,
                                datetime.now(timezone.utc).isoformat(), "TRANSPORT_ERROR",
                                {"url": url, "tool_call_id": payload["tool_call_id"],
                                 "tool_name": payload["tool_name"], "error_type": type(exc).__name__})
            self._events.append(event)
            raise RuntimeError(f"local HTTP request failed: {type(exc).__name__}") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("HTTP response body exceeds 64 KiB")
        text = raw.decode("utf-8", errors="replace")
        try:
            response_body = json.loads(text) if text else None
        except json.JSONDecodeError:
            response_body = text
        response_body = redact(response_body)
        ended = datetime.now(timezone.utc).isoformat()
        details = {
            "method": endpoint["method"], "url": url,
            "request_body": body, "status": status, "response_body": response_body,
            "tool_call_id": payload["tool_call_id"], "tool_name": payload["tool_name"],
            "started_at": started, "ended_at": ended,
        }
        self._events.append(EventRecord(str(uuid4()), operation.operation_id, endpoint["method"],
                                        started, ended, str(status), details))
        return {"http_status": status, "body": response_body, "url": url,
                "tool_call_id": payload["tool_call_id"], "tool_name": payload["tool_name"]}

    def events(self) -> tuple[EventRecord, ...]:
        return tuple(self._events)

    def snapshot(self) -> Mapping[str, Any]:
        return {"http_responses": [{"operation_id": event.trace_id, "status": event.outcome,
                                    "tool_call_id": event.details.get("tool_call_id"),
                                    "tool_name": event.details.get("tool_name"),
                                    "body": event.details.get("response_body")}
                                   for event in self._events]}

    def check(self, constraint_ids: tuple[str, ...]) -> tuple[str, ...]:
        assert self._target is not None
        configured = {item["constraint_id"]: item for item in self._target["constraints"]}
        if set(constraint_ids) != set(configured):
            raise ValueError("unsupported HTTP constraint IDs")
        by_operation = {event.trace_id: event for event in self._events}
        required_operations = {
            operation_id
            for constraint in configured.values()
            for operation_id in (constraint.get("operation_id"), constraint.get("left_operation_id"),
                                 constraint.get("right_operation_id"))
            if operation_id is not None
        }
        if not required_operations <= set(by_operation):
            raise UnableToDetermine("one or more constrained HTTP operations did not produce a response")
        violations = []
        for identity in constraint_ids:
            constraint = configured[identity]
            if constraint["kind"] == "http_status":
                event = by_operation[constraint["operation_id"]]
                failed = int(event.outcome) != constraint["equals"]
                trigger = constraint["operation_id"]
            elif constraint["kind"] == "json_equals":
                event = by_operation[constraint["operation_id"]]
                try:
                    failed = _json_pointer(event.details["response_body"], constraint["pointer"]) != constraint["equals"]
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    raise UnableToDetermine("response JSON pointer is unavailable") from exc
                trigger = constraint["operation_id"]
            else:
                left = by_operation[constraint["left_operation_id"]]
                right = by_operation[constraint["right_operation_id"]]
                try:
                    failed = (_json_pointer(left.details["response_body"], constraint["pointer"])
                              != _json_pointer(right.details["response_body"], constraint["pointer"]))
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    raise UnableToDetermine("response JSON pointer is unavailable") from exc
                trigger = constraint["right_operation_id"]
            if failed:
                violations.append(f"{identity}:{trigger}")
        return tuple(violations)

    def fingerprint(self, scenario: Scenario, steps: tuple[TraceStep, ...],
                    violations: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(f"{violation.split(':', 1)[0]}|{violation.split(':', 1)[1]}"
                            for violation in violations))

    def close(self) -> None:
        return None
