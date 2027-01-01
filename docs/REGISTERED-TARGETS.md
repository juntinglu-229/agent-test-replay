# Registered targets: design and verified acceptance

This portfolio prototype uses only two bounded local synthetic adapters: reservation_v1 and order_inventory_v1. Their common execution path uses SQLite task DAG, worker processes, monotonic fences, prepared/committed receipts and independent QA. Reservation reuses the existing P3 checker. Order is a separately implemented stock decrement and order ledger with a fixed 7 synthetic credits per item. No external URL/code/workflow import or real orders.

## Preregistered eight cases

| Target | Mode | Limit | Qty | Observed units | QA / run |
|---|---|---:|---:|---:|---|
| Reservation | normal | 1 | 1 | 1 | PASS / SUCCEEDED |
| Reservation | normal | 8 | 3 | 3 | PASS / SUCCEEDED |
| Reservation | faulty | 1 | 1 | 2 | FAIL / BLOCKED |
| Reservation | faulty | 8 | 3 | 6 | FAIL / BLOCKED |
| Order | normal | 1 | 1 | 1 | PASS / SUCCEEDED |
| Order | normal | 8 | 3 | 3 | PASS / SUCCEEDED |
| Order | faulty | 1 | 1 | 2 | FAIL / BLOCKED |
| Order | faulty | 8 | 3 | 6 | FAIL / BLOCKED |

Actual local candidate matrices preserved separate results, and 24 unique run DBs were read-only checked. Each case has four actual tasks, five attempts, one final durable effect receipt; first worker receives HTTP503 after the local synthetic target commits, actual process termination before local receipt, actual live units observed before retry, second fence takeover and stale task/effect write rejection. The under-capacity order fault allows stock 8 / qty 3 to sell 6 and credit 42: independent retry/idempotency fingerprint blocks it. Negative stock is an additional predicate in the 1/1 fault. Third synthetic duplicate is rejected. This tests one controlled recovery window, not general precommit or across-host failures.

## Acceptance and known negative results

The Windows candidate was independently accepted after review. The order QA originally accepted some contradictory identity/timing data; actual-pass mutation tests and copied real DB transaction controls now reject those. Invalid/non-2xx surviving order responses cannot become COMMITTED: actual target commit plus ambiguous 503 leaves terminal FAILED/PREPARED, not a silent success. The order contract cannot pass a reservation or legacy workflow.

The new panel originally could accept paired old job files and allow a late history response A to overwrite B. Review reproduced those; the fixed version uses an atomically persisted independent job/run/complete-result SHA and exact local DB verification plus browser response generations and canonical request binding. Negative controls cover same-config old-pair replacement, altered attempt/effect/crash/stale data, stale A/B, A/new-run and A/technical replies, wrong POST identity and wrong GET SHA. An actual lost browser POST response retries the same request ID, creating exactly one job. History selection launches no execution.

A first fixed complete run had 204 passes and one test failure: on Windows an oversize actively sending client can receive WinError10053 when the server refuses its unread body. The server limit was not widened or body consumed. Repeated actual local requests returned HTTP400 and an oversized header-only declaration was immediately refused; independent zero job/output check remains mandatory. The test contract allows HTTP400 or fail-closed client disconnect only for that oversize case. Deep JSON must still return HTTP400. The final local candidate passed 205 platform and 69 root tests, 15 new-panel Edge actions, six race/identity controls, 23 original P4 actions, all without browser page errors. The actual CLI startup health/page check succeeded on a fresh local port. Symlink creation was denied by Windows privilege (1314); actual symlink branch unverified. No production or Linux claims.

Run the commands in [platform README](../platform/README.md) to independently reproduce results. Public source includes ordinary tests and synthetic fixtures, not private raw runtime DBs, logs, screenshots or user data. No paid models are required. The existing published V5 fixture-binding and P4 page remain separate and unchanged.
