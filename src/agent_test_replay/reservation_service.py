"""Synthetic local inventory/reservation service with a retry-idempotency fault."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class SyntheticReservationService:
    def __init__(self, port: int = 0):
        self._scopes: dict[str, dict] = {}
        state = self._scopes

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return None

            def _send(self, status: int, payload: dict):
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _scope(self):
                identity = self.headers.get("X-ATR-Run-Scope", "")
                if not identity or len(identity) > 100:
                    self._send(400, {"error": "run_scope_required"})
                    return None
                return state.setdefault(identity, {"reservations": [], "tool_calls": {}})

            def do_GET(self):
                scope = self._scope()
                if scope is None:
                    return
                parts = urlsplit(self.path).path.strip("/").split("/")
                if len(parts) == 3 and parts[1] == "inventory":
                    self._send(200, {"sku": parts[2], "capacity": 1,
                                     "reserved": sum(item["quantity"] for item in scope["reservations"]),
                                     "available": 1 - sum(item["quantity"] for item in scope["reservations"])})
                elif len(parts) == 3 and parts[1] == "reservations":
                    reservation = next((item for item in scope["reservations"] if item["id"] == parts[2]), None)
                    self._send(200, reservation or {"error": "not_found"})
                else:
                    self._send(404, {"error": "not_found"})

            def do_POST(self):
                scope = self._scope()
                if scope is None:
                    return
                if urlsplit(self.path).path.rstrip("/").endswith("/reservations"):
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        if length < 1 or length > 4096:
                            raise ValueError("size")
                        body = json.loads(self.rfile.read(length))
                    except (ValueError, json.JSONDecodeError):
                        self._send(400, {"error": "invalid_body"})
                        return
                    if body != {"sku": "synthetic-slot", "quantity": 1}:
                        self._send(422, {"error": "unsupported_synthetic_reservation"})
                        return
                    tool_call_id = self.headers.get("X-Agent-Tool-Call-ID", "")
                    if not tool_call_id or len(tool_call_id) > 120:
                        self._send(400, {"error": "tool_call_id_required"})
                        return
                    mode = urlsplit(self.path).path.strip("/").split("/")[0]
                    previous = scope["tool_calls"].get(tool_call_id)
                    if mode == "normal" and previous:
                        self._send(200, {"id": previous["id"], "sku": previous["sku"],
                                         "quantity": previous["quantity"], "reused": True})
                        return
                    reservation = {"id": f"r-{len(scope['reservations']) + 1}",
                                   "sku": body["sku"], "quantity": body["quantity"],
                                   "status": "held", "tool_call_id": tool_call_id}
                    scope["reservations"].append(reservation)
                    if not previous:
                        scope["tool_calls"][tool_call_id] = reservation
                        # Simulate a lost acknowledgement after the side effect committed.
                        self._send(503, {"error": "acknowledgement_lost_after_commit"})
                        return
                    # Injected defect: retry of the same tool call creates another hold.
                    self._send(201, {"id": reservation["id"], "sku": reservation["sku"],
                                     "quantity": reservation["quantity"], "reused": False})
                    return
                self._send(404, {"error": "not_found"})

        if not 0 <= port <= 65535:
            raise ValueError("service port must be between 0 and 65535")
        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"

    def close(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)
