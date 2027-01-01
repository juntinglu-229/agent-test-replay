import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ui = json.loads((ROOT / "ui-acceptance.json").read_text(encoding="utf-8"))
package = json.loads((ROOT / "replay-package.json").read_text(encoding="utf-8"))
cli = json.loads((ROOT / "cli-replay-output.json").read_text(encoding="utf-8"))
checks = {item["action"]: item for item in ui["checks"]}

assert checks["execute_fault"]["status"] == "VIOLATION"
assert checks["execute_fault"]["observed_http"] == [503, 201]
assert checks["replay"]["replay_matches"] is True
assert checks["shrink"]["run_id"] == package["source_run_id"]
assert checks["shrink"]["after_operations"] < checks["shrink"]["before_operations"]
assert checks["normal_control"]["status"] == "PASSED"
assert checks["normal_control"]["observed_http"] == [503, 200]
assert cli["replay_matches"] is True
assert cli["status"] == package["expected_status"]
assert cli["fingerprint"] == package["expected_fingerprint"]
assert checks["shrink"]["run_id"] == package["source_run_id"]

summary = json.loads((ROOT / "final-evidence-link.json").read_text(encoding="utf-8"))
assert summary["browser_fault_run_id"] == checks["execute_fault"]["run_id"]
assert summary["browser_replay_run_id"] == checks["replay"]["run_id"]
assert summary["browser_shrink_run_id"] == package["source_run_id"] == summary["package_source_run_id"]
assert summary["normal_control_run_id"] == checks["normal_control"]["run_id"]
assert summary["cli_replay_run_id"] == cli["run"]["run_id"]
assert summary["cli_replay_matches"] is True
assert summary["fingerprint"] == cli["fingerprint"]
print("Recorded synthetic browser/package/CLI evidence links agree.")
