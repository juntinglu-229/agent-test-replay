import argparse
import json

from .core import Operation, Scenario, run_scenario
from .order_adapter import OrderAdapter
from .replay import load_scenario, record, replay
from .shrink import shrink, shrink_json
from .experiment import write_baseline
from .pipeline import demo_pipeline
from .workbench import serve
from .corpus import batch_gate, write_junit
from .offline_eval import write_report as write_offline_report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["demo", "record", "replay", "shrink", "experiment-baseline", "demo-pipeline", "workbench", "corpus-gate", "offline-eval"])
    parser.add_argument("input", nargs="?")
    parser.add_argument("output", nargs="?")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="agent-test-replay-workbench.db")
    args = parser.parse_args()
    if args.command == "demo":
        adapter = OrderAdapter()
        try:
            scenario = Scenario(
                "demo", adapter.target_id, adapter.version, 1,
                {"sku": "demo-sku", "available": 2},
                (
                    Operation("create", "create_order", {"sku": "demo-sku", "quantity": 1,
                                                         "amount_cents": 1000, "key": "create-1"}),
                    Operation("start", "start_payment", {"order_ref": "create", "key": "pay-1"}),
                    Operation("callback", "payment_callback", {"attempt_ref": "start", "succeeded": True}),
                ),
                adapter.constraints,
            )
            run = run_scenario(scenario, adapter)
            print(json.dumps({"scenario_id": run.scenario_id, "status": run.status,
                              "steps": [step.outcome for step in run.steps],
                              "events": len(run.events), "violations": run.violations}, ensure_ascii=False))
        finally:
            adapter.close()
    elif args.command == "record":
        if not args.input or not args.output:
            parser.error("record requires scenario JSON and output JSON paths")
        try:
            run = record(load_scenario(args.input), args.output)
        except ValueError as exc:
            print(json.dumps({"status": "INVALID_INPUT", "error": str(exc)}, ensure_ascii=False))
            raise SystemExit(2) from exc
        print(json.dumps({"status": run.status, "fingerprint": run.fingerprint,
                          "steps": len(run.steps), "events": len(run.events)}, ensure_ascii=False))
    elif args.command == "replay":
        if not args.input:
            parser.error("replay requires a recorded JSON path")
        try:
            run, same = replay(args.input)
        except ValueError as exc:
            print(json.dumps({"status": "INVALID_INPUT", "error": str(exc)}, ensure_ascii=False))
            raise SystemExit(2) from exc
        print(json.dumps({"status": run.status, "same_failure": same,
                          "fingerprint": run.fingerprint}, ensure_ascii=False))
    elif args.command == "shrink":
        if not args.input or not args.output:
            parser.error("shrink requires scenario JSON and output JSON paths")
        try:
            result = shrink(load_scenario(args.input))
        except ValueError as exc:
            print(json.dumps({"status": "INVALID_INPUT", "error": str(exc)}, ensure_ascii=False))
            raise SystemExit(2) from exc
        from pathlib import Path
        Path(args.output).write_text(json.dumps(shrink_json(result), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "REDUCED", "original_length": len(result.original.operations),
                          "reduced_length": len(result.reduced.operations), "attempt_count": len(result.attempts),
                          "elapsed_seconds": result.elapsed_seconds, "exhausted": result.exhausted}, ensure_ascii=False))
    elif args.command == "experiment-baseline":
        if not args.input:
            parser.error("experiment-baseline requires output JSON path")
        report = write_baseline(args.input)
        print(json.dumps({"status": "COMPLETE", "runs": len(report["results"]),
                          "agent_status": report["agent_status"]}, ensure_ascii=False))
    elif args.command == "demo-pipeline":
        if not args.input or not args.output:
            parser.error("demo-pipeline requires target ID and output directory")
        result = demo_pipeline(args.input, args.output)
        print(json.dumps(result, ensure_ascii=False))
    elif args.command == "workbench":
        serve(port=args.port, db_path=args.db)
    elif args.command == "corpus-gate":
        if not args.input:
            parser.error("corpus-gate requires a failure package or manifest JSON")
        from pathlib import Path
        source = Path(args.input)
        paths = json.loads(source.read_text(encoding="utf-8")) if source.suffix.lower() == ".json" and '"packages"' in source.read_text(encoding="utf-8")[:1000] else [source]
        if isinstance(paths, dict): paths = paths.get("packages", [])
        report = batch_gate(paths)
        if args.output: Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        write_junit(report, str(source.with_suffix(".junit.xml")))
        print(json.dumps(report, ensure_ascii=False))
        if not report["passed"]: raise SystemExit(1)
    elif args.command == "offline-eval":
        if not args.input or not args.output: parser.error("offline-eval requires JSON and Markdown output paths")
        result = write_offline_report(args.input, args.output)
        print(json.dumps({"status":"COMPLETE", "rows":len(result["rows"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()


