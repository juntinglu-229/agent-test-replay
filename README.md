# Agent Test Replay

A locally runnable, constraint-aware regression workbench for reproducing failures in stateful APIs. Record a structured scenario and its operation/state evidence, replay the original execution against a fresh state, then shrink the failure-inducing sequence without losing its stable business-constraint fingerprint.

This is a reproducible portfolio prototype. It currently includes two controlled demonstration domains: order lifecycle and document REST APIs. General-purpose Agent tool traces and OpenAPI import are future work, not features claimed in V4.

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

## Reproduce the experiments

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

See the [V4 benchmark outputs](evidence/v4/) (and [V3 baseline](evidence/v3/)). Earlier real-model experiments retained a negative result: 30/30 structurally valid model candidates, but 0/30 hit the controlled defect. Raw model request/response and usage artifacts, live database files and private workspace notes are not part of this release.

## Project layout

- `src/agent_test_replay/` — execution core, target adapters, constraint checker, replay/shrink, CLI and local workbench
- `samples/` — synthetic scenario JSON fixtures
- `tests/` — automated regression tests
- `evidence/v3/`, `evidence/v4/` — deterministic benchmark snapshots

## Scope and roadmap

V4 is an offline/local prototype. Planned work includes a generic loopback HTTP testing target, OpenAPI ingestion, deterministic multi-tool Agent trace replay, causal explanation and regression export. These are not completed features of this release.
