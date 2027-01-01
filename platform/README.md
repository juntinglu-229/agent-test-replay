# Agent Reliability Platform

A local developer-facing prototype that executes typed synthetic task DAGs with durable state, process leases and independent QA. It reuses the existing root Agent Test Replay V5 engine rather than replacing it.

## Architecture

- **Replay engine (repository root):** records stateful HTTP scenarios, compares operation and state evidence, verifies stable business-constraint fingerprints and reduces failing sequences.
- **Reliability platform (`platform/`):** a durable SQLite queue and DAG, local worker subprocesses, lease/monotonic fencing, durable effect receipts and idempotency. The developer workbench starts actual synthetic normal or deliberately faulty reservation tasks, shows progress and terminal status, and exposes evidence and QA on demand.
- **Dual QA:** the frozen V5 CLI independently reproduces a fixed synthetic fixture in a separate scope. A second checker binds the current run's task/attempt/fence/effect records, expected quantity/capacity and before/after state to independent live read-only synthetic HTTP queries. Only both PASS can transition from QA_PENDING to SUCCEEDED; FAIL/UNKNOWN/ERROR block. This is not a claim that the fixed fixture directly replays the current run.

Compared with a trace-only viewer or a retry-only demonstration, this prototype exercises the boundary between durable execution recovery, business invariants, and auditable evidence. It is not a comparative benchmark against commercial platforms, and no claims of general superiority or production reliability are made.

## Run the workbench

Python 3.11. From the repository root install the local test/runtime dependencies:

```bash
python -m pip install -r requirements-test.txt -r platform/requirements-test.txt
cd platform
```

PowerShell:

```powershell
$env:PYTHONPATH='src'
python -m agent_reliability_poc.p2_workbench --port 8890 --data data/p2-workbench
```

For POSIX shells set `PYTHONPATH=src` before the same Python command. Browse to `http://127.0.0.1:8890/`; choose normal recovery or intentionally faulty recovery. Each explicit new run uses an independent simulated scope. Repeating the same submission ID is idempotent; an interrupted active job is not automatically resubmitted. Choose an unused port/data directory. No external API key or model is needed. Only synthetic orders are supported.

Source binding is portable within the Git checkout: 33 V5 Python sources are checked against their canonical Git text bytes (CRLF→LF only); two fixtures are pinned by raw SHA-256 with Git text conversion disabled. The manifest preserves the Git blob IDs and historical raw-source identifiers for provenance. This is a local integrity check, not signed remote attestation. Windows verification was performed; Linux execution has not been verified.

## Run tests and scheduling experiment

From `platform/`:

```powershell
$env:PYTHONPATH='src'
python -m pytest -q
python -m agent_reliability_poc.p1_benchmark --plan fixtures/p1-plan.json --out evidence/p1-new
python scripts/p1_verify.py --plan fixtures/p1-plan.json --out evidence/p1-new
```

Use a new output directory for every experiment. Browser development acceptance is optional: install `requirements-browser.txt` and an available Playwright Chromium browser, or specify an existing Chromium-compatible executable with `--browser-executable`. Then run `python scripts/p2_browser_acceptance.py --out evidence/browser-new`. Runtime databases, logs, screenshots and browser outputs are deliberately not tracked or distributed.

## Measured local prototype evidence

The accepted independent P1 synthetic scheduler experiment comprised 25 four-task DAGs (100 actual business tasks) and 30 controlled process interruptions. In the final run, 20 normal runs passed both QA checks with one reservation each; five deliberately faulty runs were blocked by both QA checks with two reservations each. All 30 stale task completion attempts and 25 stale effect receipts were rejected, with no unfinished tasks or leftover leases in that run. The fault injection and infrastructure interruption counts are distinct; this experiment is not a production throughput or reliability estimate. The original P2 acceptance executed 20 browser interactions across desktop/tablet/mobile and four actual synthetic workflows, with two normal and two blocked results; 112 tests passed before the publication portability changes. Publication-specific verification is recorded below.

## Limits

Only predefined local synthetic reservation examples; no general workflow import, production deployment, distributed failover, real external orders, arbitrary-service exactly-once, production security, uptime or performance claims. The queue's restart test verifies a persisted active-state marker, not a full OS-kill of the workbench server. Real worker subprocess interruption and takeover are tested. The short-lease host timing failures observed during the prototype were retained locally; a 0.8 s controlled demo budget is not a production lease recommendation. No third-party dependency source or proprietary assets are bundled; dependencies are installed separately under their own terms. Public availability alone does not establish a new license.

### Publication verification

The publication candidate was tested in an independent Windows checkout with the existing pinned local dependencies (Python 3.11, pytest 8.3.4). Root V5: **69/69 tests passed (167.80 s)**. Platform after canonical source verification and raw fixture portability checks: **113/113 tests passed (100.46 s)**. An independent local Chromium-compatible browser developer regression performed **20 interactions at three viewport sizes** with four actual synthetic workflows and zero page errors. The additional test checks equivalent LF/CRLF source checkouts, substantive source changes, omitted/extra source paths and raw-fixture byte changes. Only source, synthetic fixtures, tests and reproduction instructions are published; raw local execution records stay local. No Linux runtime claim.
