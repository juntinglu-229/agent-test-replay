# V5 recorded synthetic evidence

This directory contains a minimal public copy of the accepted local synthetic experiment, not production data.

- `ui-acceptance.json`: fault execution, deterministic replay, 4-to-3 operation shrink, and normal control.
- `replay-package.json`: the browser-exported minimal synthetic scenario with the recorded source run ID; only the reproduction command was adjusted to this repository's relative path. Use an explicit fresh local synthetic target override, not the previously recorded ephemeral port.
- `cli-replay-output.json`: independent CLI result against a fresh synthetic loopback service.
- `final-evidence-link.json`: matching recorded run IDs and constraint fingerprints. Screenshot references were omitted here because screenshot binaries are not part of the public release.
- `verify_final_evidence.py`: read-only consistency check over those files.
- `ui_acceptance.py`: portable local Edge/Playwright reproduction utility; writes fresh screenshots and JSON to an ignored artifacts directory, not these historical snapshots.

The failure is intentionally seeded: a reservation write succeeds but its acknowledgement is lost (503). A retry with the same tool call ID returns 201 instead of the expected 200 and reserves again. The independent checker detects both incorrect retry status and duplicate side effect, and the normal control passes. This does not establish real-world defect-discovery accuracy or a generalized Agent testing benchmark.

```bash
python evidence/v5/verify_final_evidence.py
```

See [the reproduction guide](../../docs/V5-local-http-agent-replay.md) and the main README. No actual user traces, database, model call records, API credentials, private logs or original screenshots are included.
