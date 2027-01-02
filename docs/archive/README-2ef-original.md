# Real upstream regression study: PocketBase #4704

Agent Test Replay reproduces a known historical regression across two unmodified official releases of the real PocketBase REST/SQLite application: the same `HTTP 200` escaped literal-percent query returns one instead of three expected records on v0.22.7, and all three on v0.22.8. See [actual evidence, fixed controls and reproducible commands](../../docs/POCKETBASE-REGRESSION.md). This is a published upstream issue reproduction, not a newly discovered vulnerability or generalized performance claim.

---

# Real local policy application integration

An isolated fixed-policy integration exercises the actual pinned offline Policy application through existing Replay HTTP mechanisms, with a strict new local endpoint, controlled real outage/recovery and verifiable synthetic exports. See [the local integration demonstration, commands and limits](../../docs/POLICY-INTEGRATION.md). Original V5 and the registered reliability platform remain unchanged.

---

# Agent Test Replay

A locally runnable, constraint-aware regression workbench for reproducing failures in stateful APIs. Record a structured scenario and its operation/state evidence, replay the original execution against a fresh state, then shrink the failure-inducing sequence without losing its stable business-constraint fingerprint.

This is a reproducible portfolio prototype. V4 includes two controlled domains (order lifecycle and document REST APIs). V5 adds a restricted local HTTP/OpenAPI prototype and a deterministic multi-tool reservation Agent on synthetic services; broader real-Agent integrations are not yet established.

## Features

- Shared Trace, Target and Adapter contracts, version validation and independent business-rule checks.
- Deterministic record/replay with stable failure fingerprints and execution evidence.
- Dependency-aware sequence reduction for stateful failures.
- Browser workbench, local SQLite history, evidence comparison, JSON/JUnit output, CLI and regression gates.
- A V4 equal-budget baseline comparison evaluating controlled seeded failures, legality of candidate sequences, coverage and shrink/replay stability.

## Quick start

Requires Python 3.11+. The default workbench and deterministic benchmark use no paid model APIs.

```bash
python -m pip install -r requirements-test.txt
python -m pytest -q
```

PowerShell:

```powershell
./start-workbench.ps1
```

Linux/macOS:

```bash
PYTHONPATH=src python -m agent_test_replay.cli workbench
```

Open http://127.0.0.1:8765/workbench-v2/ locally. The workbench is a single-machine development tool; do not expose it to untrusted networks. The local SQLite database is generated on demand and is excluded from version control.

## V5 local HTTP / Agent tool replay

V5 accepts a restricted local OpenAPI JSON contract and an explicit loopback HTTP target. A deterministic (non-LLM) Agent records tool call IDs, arguments, HTTP responses and business-state evidence. A synthetic reservation endpoint deliberately loses acknowledgement after commit; the faulty implementation repeats a side effect on retry, while the normal control reuses the original result. Replay compares independent constraint fingerprints, and dependency-aware shrinking removes the unnecessary first inventory read (4 -> 3 operations).

Start a separate V5 workbench (the older V4 workbench remains available):

```powershell
./start-v5-workbench.ps1
./check-v5-workbench.ps1
```

Or from a POSIX shell:

```bash
PYTHONPATH=src python -m agent_test_replay.http_workbench --port 8766 --db workbench-data/v5-workbench.db
```

Open http://127.0.0.1:8766/ locally. To reproduce the exported minimal failing sequence, start the synthetic service on a separate terminal:

```powershell
$env:PYTHONPATH = "src"
python -m agent_test_replay.http_cli serve --port 8767
```

Then in another terminal:

```powershell
$env:PYTHONPATH = "src"
python -m agent_test_replay.http_cli replay evidence/v5/replay-package.json --base-url http://127.0.0.1:8767/faulty
python evidence/v5/verify_final_evidence.py
```

The recorded V5 acceptance reported 64 full Python tests and 8 final HTTP-focused checks, actual local browser execution/replay/shrink/normal-control evidence and a matching exported-package CLI replay. See [recorded evidence](../../evidence/v5/README.md) and [reproduction guide](../../docs/V5-local-http-agent-replay.md). For a fresh browser demo, install Playwright in the local test environment, ensure Microsoft Edge is installed, and run `python evidence/v5/ui_acceptance.py` while the V5 workbench is running.

**Publication hardening:** the workbench checks the exact bound loopback Host/port on all requests. Every write requires UTF-8 JSON; browser-supplied Origin and Fetch Metadata must be same-origin, while a native local JSON client can omit browser-only headers. This is a local browser boundary, not authentication. Built-in reservation IDs are reserved. Replaying or shrinking an unchanged built-in historical contract reconnects to the currently running synthetic service after restart, preserving the original record. The isolated hardened release passed 69 Python regression tests (including 13 HTTP-focused tests), the same-origin browser workflow, and independent synthetic package CLI replay. Custom targets keep their recorded contract and URL. Their exported replay command does not start or redirect to the reservation demonstration; start the corresponding controlled service yourself (or choose a validated explicit loopback override).

The V5 target is explicitly limited to local synthetic or controlled loopback services. External hosts, redirects, authentication configurations, unsafe OpenAPI features and oversized requests/responses are rejected. Do not expose the local workbench to untrusted networks or use real write/production endpoints. No external model calls are required.

## Reproduce the V4 experiments

From PowerShell:

```powershell
$env:PYTHONPATH = "src"
python -m agent_test_replay.cli demo
python -m agent_test_replay.cli record samples/late_payment_fault.json replay-fault.json
python -m agent_test_replay.cli replay replay-fault.json
python -m agent_test_replay.cli shrink samples/late_payment_noisy_fault.json shrink-result.json
python -m agent_test_replay.benchmark_v4
```

Use `export PYTHONPATH=src` instead on Linux/macOS.

Recorded V4 validation: 56 pytest tests passed; 24 equal-budget trials; constraint-aware candidates 30/30 structurally valid, and both controlled injected failure classes were detected in 3/3 seeds. The original noisy order and stale-document sequences reduced from 6 to 4 and 10 to 3 steps, respectively. These results are limited to the supplied synthetic domains and are not evidence of defect detection in arbitrary production systems.

See the [V4 benchmark outputs](../../evidence/v4/) (and [V3 baseline](../../evidence/v3/)). Earlier real-model experiments retained a negative result: 30/30 structurally valid model candidates, but 0/30 hit the controlled defect. Raw model request/response and usage artifacts, live database files and private workspace notes are not part of this release.

## Project layout

- `src/agent_test_replay/` — execution core, target adapters, constraint checker, replay/shrink, CLI and local workbench
- `samples/` — synthetic scenario JSON fixtures
- `tests/` — automated regression tests
- `evidence/v3/`, `evidence/v4/` — deterministic benchmark snapshots

## Scope and roadmap

V5 is a restricted, offline/local prototype. The generalization to arbitrary production Agent traces, broad OpenAPI support, benchmark comparisons at realistic scale and external service integrations remain future work. Synthetic controlled evidence is not a claim of general defect-detection superiority.

## Reliability platform (separate local prototype)

The `platform/` directory adds a durable synthetic-task scheduler and developer workbench on top of the unchanged Replay V5 engine. P3 supports bounded configurable synthetic reservation scenarios with a current-run-specific QA gate; the earlier P2 fixed-fixture workflow remains available. See [platform documentation](../../platform/README.md) for architecture, reproducibility and scope.

## Latest P4 reliability workbench

The [platform documentation](../../platform/README.md) includes a one-command local startup, fixed normal and deliberately faulty examples, bounded custom inputs, actionable results and independently checked execution evidence. P4 retains the root V5 engine and the existing public synthetic fixtures. It is a local synthetic prototype, not an arbitrary Agent or production reliability platform.

## Registered two-target recovery workbench

The [latest reliability platform](../../platform/README.md) adds a real local panel and CLI for two registered synthetic targets (reservation and order/inventory ledger), with a common process-recovery engine, target-specific independent QA and bound run evidence. It preserves the prior V5/P4 entry points. See [acceptance and scope](../../docs/REGISTERED-TARGETS.md). This is not a general Agent or production reliability service.

## Windows one-command launch and evidence export

Run `./start-registered-workbench.ps1` from PowerShell (or invoke its absolute path from any working directory), then open the local 8893 panel. Stop only this launcher-owned instance with `./stop-registered-workbench.ps1`. The selected completed synthetic Run offers a bounded evidence JSON download and independent offline verification command. See [platform delivery instructions](../../platform/README.md).

See [verified delivery scope and known limitations](../../docs/DELIVERY.md).

## Unified local QA Studio

The [QA Studio](../../docs/QA-CONSOLE.md) is a separate user-facing entry with a complete target → fixed scenario → actual run → diagnosis → independent replay → evidence workflow, and recorded real PocketBase comparison. Run `python -B scripts/qa_console.py --out workbench-data/qa-studio --port 8895` and open http://127.0.0.1:8895/; optional actual-policy and recorded-study connectors are described in the guide. Existing 8893/8894/V5 entry points remain unchanged.

## Paired run comparison

The [paired QA comparison](../../docs/QA-COMPARE.md) adds a read-only reference A / candidate B workflow for independently bound completed runs, fixed-condition eligibility, directed observed differences and offline verification of both original evidence packages with separate external anchors. Controlled faults, repeated runs and uncertain results remain distinct. Existing single-run and recorded historical study entries remain unchanged.

## Portable registered pair reproduction

The [portable reproduction flow](../../docs/QA-REPRODUCE.md) imports an explicitly chosen verified registered normal/fault comparison and three independent anchors, previews a bounded recipe without running, then submits two fresh independent synthetic jobs only on explicit authorization. Durable same-ID recovery and existing paired proof let another local workspace reproduce the observed controlled failure without arbitrary inputs or retaining the source package.

### Independent receipt handoff

For a compatible normal-A/fault-B registered comparison, export the paired evidence and separately save the small independent anchor receipt; verify and preserve the three anchors through a trusted independent channel. In another local workspace, explicitly choose the evidence and separately verified receipt, or enter the hashes manually. Preview remains read-only; start still uses the existing strict server verifier and explicit authorization. This is unsigned local evidence, not secure transport. See [portable reproduction](../../docs/QA-REPRODUCE.md).
