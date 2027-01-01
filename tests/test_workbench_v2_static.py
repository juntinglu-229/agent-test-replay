import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener
import pytest
from agent_test_replay.workbench import RunStore, make_handler

def test_reviewed_workbench_v2_static_and_legacy(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(RunStore(tmp_path / "runs.db")))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"
    local = build_opener(ProxyHandler({}))
    try:
        with local.open(base + "/") as response:
            assert b"/workbench-v2/" in response.read()
        for name, mime in [("", "text/html"), ("index.html", "text/html"), ("style.css", "text/css"), ("viewmodel.js", "application/javascript"), ("api-adapter.js", "application/javascript"), ("app.js", "application/javascript")]:
            with local.open(base + "/workbench-v2/" + name) as response:
                assert response.headers.get_content_type() == mime
                assert response.headers["X-Content-Type-Options"] == "nosniff"
                assert "default-src 'self'" in response.headers["Content-Security-Policy"]
                assert response.read()
        for path in ("/workbench-v2/missing.js", "/workbench-v2/../workbench.py", "/workbench-v2/%2e%2e/workbench.py"):
            with pytest.raises(HTTPError) as caught:
                local.open(base + path)
            assert caught.value.code == 404
    finally:
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()
