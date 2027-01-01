"""Read-only, versioned local inspection API."""
from pathlib import Path

from fastapi import FastAPI, HTTPException

from .store import SCHEMA_VERSION, Store


def create_app(db_path: str | Path = "data/agent-reliability.sqlite3") -> FastAPI:
    database = Path(db_path)
    app = FastAPI(title="Agent Reliability POC", version="1.0.0")

    @app.get("/v1/health")
    def health():
        with Store(database):
            return {"status": "ok", "schema_version": SCHEMA_VERSION, "storage": "sqlite-wal"}

    @app.get("/v1/runs/{run_id}")
    def read_run(run_id: str):
        try:
            with Store(database) as store:
                return store.get_run(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail={"code": "run_not_found"}) from exc

    return app
