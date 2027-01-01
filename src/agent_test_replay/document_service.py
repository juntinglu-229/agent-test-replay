"""Controlled local REST document target used only by the test adapter."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit


class DocumentHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send(self, status: int, value: dict) -> None:
        body = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 10000:
                return None
            value = json.loads(self.rfile.read(length))
            return value if type(value) is dict else None
        except (ValueError, UnicodeDecodeError):
            return None

    def _doc_id(self) -> str | None:
        path = urlsplit(self.path).path
        if not path.startswith("/documents/"):
            return None
        doc_id = path.removeprefix("/documents/")
        return doc_id if doc_id and "/" not in doc_id else None

    def do_POST(self):
        if urlsplit(self.path).path != "/documents":
            self._send(404, {"error": "not_found"})
            return
        body = self._body()
        if body is None or set(body) != {"text"} or type(body["text"]) is not str or not body["text"]:
            self._send(400, {"error": "invalid_document"})
            return
        server = self.server
        with server.lock:
            server.next_id += 1
            doc_id = str(server.next_id)
            server.documents[doc_id] = {"id": doc_id, "text": body["text"], "version": 1}
            value = dict(server.documents[doc_id])
        self._send(201, value)

    def do_GET(self):
        if urlsplit(self.path).path == "/__state":
            with self.server.lock:
                value = {key: dict(doc) for key, doc in self.server.documents.items()}
            self._send(200, {"documents": value})
            return
        doc_id = self._doc_id()
        with self.server.lock:
            doc = self.server.documents.get(doc_id)
            value = dict(doc) if doc else None
        self._send(200, value) if value else self._send(404, {"error": "not_found"})

    def do_PUT(self):
        doc_id = self._doc_id()
        body = self._body()
        if not doc_id or body is None or set(body) != {"text", "expected_version"} or type(body["text"]) is not str or not body["text"] or type(body["expected_version"]) is not int:
            self._send(400, {"error": "invalid_update"})
            return
        with self.server.lock:
            doc = self.server.documents.get(doc_id)
            if doc is None:
                status, value = 404, {"error": "not_found"}
            elif doc["version"] != body["expected_version"] and not self.server.allow_stale:
                status, value = 409, {"error": "stale_version"}
            else:
                doc["version"] += 1
                doc["text"] = body["text"]
                status, value = 200, dict(doc)
        self._send(status, value)

    def do_DELETE(self):
        doc_id = self._doc_id()
        with self.server.lock:
            existed = self.server.documents.pop(doc_id, None)
        self._send(204, {}) if existed else self._send(404, {"error": "not_found"})


class DocumentServer:
    def __init__(self, allow_stale: bool = False) -> None:
        from threading import Lock
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), DocumentHandler)
        self.http.documents = {}
        self.http.next_id = 0
        self.http.allow_stale = allow_stale
        self.http.lock = Lock()
        self.thread = Thread(target=self.http.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.http.server_port}"

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.http.shutdown()
        self.thread.join(timeout=5)
        self.http.server_close()
