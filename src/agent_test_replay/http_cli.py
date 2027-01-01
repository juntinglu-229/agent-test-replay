"""Replay an exported local HTTP trace or start the synthetic reservation service."""

import argparse
import json
import threading
from dataclasses import asdict
from pathlib import Path

from .http_contract import validate_loopback_base_url, validate_target_spec
from .replay import execute_fresh, scenario_from_json
from .reservation_service import SyntheticReservationService
from .safe_log import redact


def replay_package(path: str | Path, base_url: str | None = None) -> dict:
    package = json.loads(Path(path).read_text(encoding="utf-8"))
    required = {"package_version", "scenario", "expected_status", "expected_fingerprint",
                "source_run_id", "reproduction_command"}
    if type(package) is not dict or set(package) != required or package["package_version"] != 1:
        raise ValueError("unsupported replay package")
    scenario_data = package["scenario"]
    if base_url is not None:
        validate_loopback_base_url(base_url)
        target = scenario_data.get("initial_fixture", {}).get("http_target")
        if type(target) is not dict:
            raise ValueError("package does not contain an HTTP target")
        target = dict(target)
        target["base_url"] = base_url.rstrip("/")
        scenario_data = dict(scenario_data)
        scenario_data["initial_fixture"] = {"http_target": validate_target_spec(target)}
    scenario = scenario_from_json(scenario_data)
    run = asdict(execute_fresh(scenario))
    matches = (run["status"] == package["expected_status"]
               and list(run["fingerprint"]) == package["expected_fingerprint"])
    return {"status": run["status"], "fingerprint": run["fingerprint"],
            "replay_matches": matches, "run": run}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    replay_parser = subparsers.add_parser("replay", help="run an exported replay package")
    replay_parser.add_argument("package")
    replay_parser.add_argument("--base-url", help="explicit loopback target URL override")
    service_parser = subparsers.add_parser("serve", help="start the synthetic reservation test service")
    service_parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    if args.command == "serve":
        service = SyntheticReservationService(args.port)
        print(f"synthetic service ready at {service.base_url}", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            service.close()
        return
    result = replay_package(args.package, args.base_url)
    print(json.dumps(redact(result), ensure_ascii=False, indent=2))
    if not result["replay_matches"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
