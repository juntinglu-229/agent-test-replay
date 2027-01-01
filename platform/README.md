# Windows launch and bound evidence export

Use the root PowerShell wrappers from any working directory (replace the path with your checkout path if elsewhere):

```powershell
./start-registered-workbench.ps1
./stop-registered-workbench.ps1
```

By default startup uses the existing Python 3.11+ interpreter, runs the registered panel on http://127.0.0.1:8893/, checks the actual local health/page and opens only that local URL. Use `-NoBrowser` for automated launch, `-Port 8894` for another free port, `-Data data/my-panel` for a separate directory relative to platform/, and `-PythonExe` to specify an already installed interpreter. Stop uses the matching port. No dependencies are installed automatically; see base setup below if runtime is missing. A port occupied by another/unverified listener is refused, not stopped. The launcher uses an owned child nonce, fresh HMAC challenge, exclusive Windows port binding and local control receipt; it does not kill by PID or process name. A stopped child can restart with the same data and preserve completed jobs. This local control assumes the local state directory is trusted. The original P4 entrypoint remains unchanged.

In the registered panel, choose a completed current Run or an explicitly labeled historical Run. Click **下载可核验证据 JSON**. It is unavailable for incomplete, unconfirmed, or mismatched result/database bindings. The file is a small canonical synthetic projection: job/run identity, SHA-256 of the caller request ID (never the raw token), original bound config/result byte hashes, fixed config projection and its hash, measured units, QA/business/fingerprint and recovery counts. Free-text scenario name, runtime paths, raw output/logs, tool scopes and process IDs are omitted. The original config/result hashes are checked by the server against local queue/result/DB, not recomputed from the omitted source inside the projection.

After download, expand the UI verification command and keep the independently confirmed expected identity and hashes separately from the downloaded file. Example syntax from platform/:

```powershell
python scripts/verify_registered_export.py "<downloaded-file>" --expected-job <job> --expected-request-sha256 <sha256> --expected-run <run> --expected-config-sha256 <sha256> --expected-result-sha256 <sha256> --expected-payload-sha256 <sha256>
```

The standalone verifier requires all six **external** anchors, strict canonical bytes/schema/types, recomputes projection/payload hashes, independent business fingerprints, recovery summary and target contract. It rejects invalid or rehashed malicious structure and entire substituted old evidence when checked against the intended external anchors. Do not take the expected anchors from the file being verified. This is local integrity and selected-run binding, not a signature, independent raw source attestation, or protection against malicious rewriting of all local state. No real business/production claim.

```powershell
# From platform/, using unique output folders
python scripts/registered_launcher_acceptance.py --out evidence/launcher-new
python scripts/registered_export_browser_acceptance.py --out evidence/export-browser-new
python -m pytest -q
```

The accepted Windows candidate passed 218 platform tests, 69 root tests, 53 real browser operations and five actual independently verified evidence downloads; see [delivery acceptance and limits](../docs/DELIVERY.md). Early invalid Host/Origin/scope requests to the synthetic order target are rejected before reading any body; a Windows sender may see the exact 403/400 or a fail-closed disconnect. Header-only exact statuses and zero effects were independently verified; invalid JSON/body fields still require exact errors. The browser script uses installed Playwright Chromium or an explicit existing `--browser-executable`. Windows runtime only; Linux and actual symlink branch are unverified. Prior controlled synthetic target/fault scope remains unchanged.

---

# Registered two-target reliability workbench

The newest local workbench exercises two **fixed synthetic targets** with a shared durable recovery engine: reservation capacity and an order/inventory ledger. Select a normal or deliberately faulty control, or bounded integer stock/capacity and quantity (1 to 8). Each explicit submit starts an actual separate run; history is read-only selection. It keeps the P4 reservation workbench and V5 Replay engine intact.

## Start the two-target panel

Python 3.11+. From repository root, install dependencies and launch:

```powershell
python -m pip install -r requirements-test.txt -r platform/requirements-test.txt
cd platform
$env:PYTHONPATH='src'; python -m agent_reliability_poc.registered_workbench --port 8893 --data data/registered-panel
```

Open http://127.0.0.1:8893/ locally. Use a fresh or matching registered-panel data directory (not the old P4 directory); an occupied port must not displace another service. Ctrl+C stops this instance. No model key, real order, remote target or arbitrary workflow is accepted.

## Reproduce the controlled recovery and verification

From platform/ (unique output directories each time):

```powershell
$env:PYTHONPATH='src'
python -m agent_reliability_poc.registered_targets run --target order_inventory_v1 --mode faulty --limit 8 --quantity 3 --out evidence/registered-fault-new
python -m agent_reliability_poc.registered_targets matrix --out evidence/registered-matrix-new
python -m pytest -q
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python scripts/registered_panel_browser_acceptance.py --out evidence/registered-browser-new
python scripts/registered_panel_race_acceptance.py --out evidence/registered-race-new
```

The optional browser scripts accept `--browser-executable` for an installed Chromium-compatible executable. Original P4 remains available below. The eight-scenario matrix actually terminates a worker after commit/ACK-loss HTTP503, checks live state before retry, performs a lease/fence takeover and checks target-specific current-run QA. Under-capacity order fault (stock 8, quantity 3) sells 6, remaining stock 2, synthetic ledger 42, and is blocked for retry idempotency rather than overflow. A surviving order worker receiving ambiguous 503 fails closed and leaves a PREPARED receipt.

The order checker independently reads live stock, confirmed orders and ledger from the same synthetic scope. The transactional Store gate recomputes submitted observations against durable records, not a signed or independent fresh-source attestation. The registered queue atomically binds job ID to run ID and entire result SHA before final status, verifies the actual per-job SQLite DB, and rejects stale or mismatched evidence. Browser view generations and request/config digest binding prevent delayed history or malformed responses from replacing the current result. This is a trusted local development prototype, not a security guarantee against malicious edits to all local state.

**Actual accepted Windows candidate:** 205 platform tests (including 157 prior P3/P4 tests), 69 root V5 tests, 15 real new panel browser operations, six real delayed-response/identity controls, and 23 preserved P4 browser operations. The fixed eight-case matrix had four normal QA passes and four deliberately faulty blocks. See [registration and acceptance notes](../docs/REGISTERED-TARGETS.md) for exact scope, retained negative results and limitations. Runtime logs, databases and screenshots are intentionally excluded.

Oversize declared HTTP body above 4096 bytes is rejected before reading; an actively sending Windows client may receive HTTP400 or fail-closed connection abort. Deep JSON must still receive HTTP400. Actual symlink creation was denied by Windows privilege (1314), so that runtime branch is unverified; invalid-path/containment guards are tested/reviewed. Linux runtime, arbitrary agents, production reliability, other crash windows, cryptographic evidence and general exactly-once are unverified.

---

# P4 First-use reliability workbench

P4 is the latest product flow of the P3 configured reservation workbench. It starts real, separate synthetic jobs: choose a normal control or deliberately faulty retry, or select a capacity/quantity from 1 to 8 with quantity <= capacity. The default view explains the result, including a fault that duplicates a reservation without exceeding capacity; QA evidence and history can be opened separately. No real orders, arbitrary agent imports or model APIs are involved.

From the repository root, install the local dependencies once:

```powershell
python -m pip install -r requirements-test.txt -r platform/requirements-test.txt
cd platform
$env:PYTHONPATH='src'; python -m agent_reliability_poc.p3_workbench --port 8892 --data data/p4-workbench
```

Open http://127.0.0.1:8892/ locally. Choose a different available port if occupied; do not stop another service. Ctrl+C stops this instance; restarting with the same data directory retains completed runs. This is a single-machine development prototype, not production safety or general exactly-once.

See the P3 section below for the unchanged current-run QA contract. For local verification from platform/ (choose new output directories):

```powershell
$env:PYTHONPATH='src'
python -m pytest -q
python scripts/p3_run_matrix.py --out evidence/p4-matrix-new
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python scripts/p4_browser_acceptance.py --out evidence/p4-browser-new
python scripts/p4_lifecycle_acceptance.py --out evidence/p4-lifecycle-new
```

The browser script also accepts `--browser-executable` for an installed Chromium-compatible executable. The P4 tests retain older root V5 and P2/P3 contracts; runtime outputs are local only. Windows verified; Linux runtime not verified.

---

# P3 configured synthetic reservation workbench

P3 extends the local reliability platform with bounded scenario configuration, rather than allowing arbitrary external APIs or executable workflows. Enter a scenario name, normal/faulty mode, capacity 1–8, and reservation quantity 1–capacity. The fixed invariants are capacity_not_exceeded and retry_is_idempotent. The UI shows the canonical configuration SHA-256 and the current run's result, history and actual evidence. Every explicit new run gets its own synthetic scope; identical request IDs and configurations deduplicate.

```powershell
cd platform
$env:PYTHONPATH='src'
python -m agent_reliability_poc.p3_workbench --port 8892 --data data/p3-workbench
```

Visit `http://127.0.0.1:8892/` locally. P3 uses an independent, bounded loopback target, real worker processes and persisted task/lease/fence/effect evidence. A controlled interruption occurs after the target commits and returns HTTP 503. Normal targets reuse the same call; deliberately faulty targets duplicate it. The current-run independent checker reads the same synthetic scope and checks the actual reservation and inventory against the durable operation identity and scenario. **P3 does not use the P2 fixed V5 fixture as its QA gate**: that fixture remains separately available for the predecessor. The configured workflow has an exclusive versioned QA contract; no stale/fixed fixture may mark it successful. A matching configuration digest is checked before target execution and is bound to current run evidence. False, missing or contradictory evidence is not PASS.

Reproduce the eight-case matrix from `platform/` (unique output directory):

```powershell
python scripts/p3_run_matrix.py --out evidence/p3-matrix-new
python scripts/p3_browser_acceptance.py --out evidence/p3-browser-new
```

The browser script accepts optional `--browser-executable`; see preceding installation instructions below. In the accepted native controlled matrix, four normal cases passed and four deliberately faulty cases were blocked. Capacity 8, quantity 3 faulty produced reserved=6, below capacity but a genuine retry-idempotency violation; capacity overflow is a separate predicate. No external requests, real orders or paid models are used. The publication candidate strengthens configuration-before-execution, workflow-contract isolation, strict numeric types and bounded target HTTP boundaries. Use a unique data directory separate from P2.

This is still a single-machine synthetic prototype; no arbitrary workflow import, production security, production recovery rate or general exactly-once claims. The V5 root engine and predecessor P2 remain available. The P3 development archive contains no public raw runtime data; the repository carries only code, synthetic inputs, tests and concise scope/metrics.

---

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

### P3 publication verification

The independently prepared Windows release checkout passed the unchanged root V5 suite (**69/69, 163.90 s**), the complete platform suite (**157/157, 133.39 s**, including the predecessor, canonical-source/fixture checks and thirteen additional P3 safety controls), eight real configured cases (four PASS/SUCCEEDED, four FAIL/BLOCKED), a 20-interaction real local Edge developer regression (two independent runs, zero page errors), and CLI health/UI entrypoint smoke. The P3 configuration hash is checked before execution and exclusive current-run QA is enforced; deliberately inconsistent data, forged numeric booleans, stale P2 contract, unsafe origins, malformed JSON and target read timeouts are tested. These are controlled synthetic local results, not a production benchmark. Runtime evidence stays outside the public repository; Linux runtime has not been tested.
