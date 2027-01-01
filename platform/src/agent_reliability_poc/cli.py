"""CLI entry point for the local Agent Reliability Platform POC."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import uvicorn

from .api import create_app
from .runner import DEFAULT_REPLAY_ROOT, run_demo_pair
from .store import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="run normal and faulty synthetic reservation cases")
    demo.add_argument("--db", default="data/poc.sqlite3")
    demo.add_argument("--evidence", default="evidence")
    demo.add_argument("--replay-root", default=str(DEFAULT_REPLAY_ROOT))
    demo.add_argument("--lease-seconds", type=float, default=0.8)
    status = sub.add_parser("status", help="read a durable run snapshot")
    status.add_argument("--db", default="data/poc.sqlite3")
    status.add_argument("--run-id", required=True)
    api = sub.add_parser("api", help="serve the read-only v1 API on loopback")
    api.add_argument("--db", default="data/poc.sqlite3")
    api.add_argument("--host", choices=["127.0.0.1"], default="127.0.0.1")
    api.add_argument("--port", type=int, default=8788)
    args = parser.parse_args()
    if args.command == "demo":
        result = run_demo_pair(args.db, args.evidence, args.replay_root, args.lease_seconds)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        raise SystemExit(0 if result["all_expectations_met"] else 1)
    if args.command == "status":
        with Store(args.db) as store:
            print(json.dumps(store.get_run(args.run_id), ensure_ascii=False, indent=2))
        return
    if args.command == "api":
        if not 1024 <= args.port <= 65535:
            parser.error("port must be between 1024 and 65535")
        uvicorn.run(create_app(args.db), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
