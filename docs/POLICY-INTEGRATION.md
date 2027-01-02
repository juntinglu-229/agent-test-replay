# Local Replay + real Policy integration

**Scope.** This is a separate fixed-policy testing entrypoint, not a general Agent runner. Replay base is `a82a08f3029a89afd46657f3447ef8ed90bfe450`; target is the unmodified user-owned Policy app at `0a1a231d248f9160934d884ed0722d0d5379fb40`, started as a separate loopback FastAPI child in offline evidence mode. Both original V5 and reliability-platform source, tests and pinned sample hashes remain unchanged. No model keys, paid calls, external endpoints or real people are used. All five questions are invented; the expected amounts are historical test assertions, not current subsidy advice.

## Three-minute demonstration

1. Prepare two independent local checkouts with `git -c core.autocrlf=false clone ...` for Replay; the existing root raw evidence fixture is byte-hash-bound, so automatic CRLF conversion of that file correctly fails its frozen platform gate. Use the Replay candidate and Policy at the exact pinned commit, with their declared Python dependencies already installed. Policy must be a dedicated clean checkout root with no untracked or ignored files (including local environment, models, caches or frontend builds); this CLI does not need those. The actual gate checks the checkout both before initial launch and every restart. The scripts never install or use models. Install Playwright for the optional browser proof. Existing Edge (or a supplied compatible executable) is required for those browser checks.
2. From Replay root, run `python -B scripts/policy_real_acceptance.py --policy <exact-policy-checkout> --out workbench-data/policy-proof-new --edge <installed-Edge-executable>`. Output directory must be new. The child binds an OS-selected free local port; no existing service is stopped. The automated desktop and mobile user actions run against the isolated fixed-policy panel, save its three actual downloads and screenshots; all child processes created by the script stop at completion. Omit `--edge` for the CLI/HTTP proof without browser.
3. Inspect `summary.json`, `browser-summary.json` and the local screenshots. Normal historical amount, 2026 document procedure, missing year, conflicting years, and 2027 unknown each pass only if actual field checks hold, even when the business answer appropriately refuses. The intentionally wrong amount expectation is a **checker negative control**, not a defect in Policy. The owned policy child is actually terminated; a guarded unserved port yields `TRANSPORT_ERROR`/`INDETERMINATE`, replay reproduces the observed failure, and a fresh child at the same port permits recovery. A status-only checker receives the same one-attempt trace as semantic checking; no advantage on actual correct cases or outage is claimed.

## Evidence and reproduction

The fixed entrypoint validates an exact preregistered scenario (no arbitrary URL, request, code, or OpenAPI import). The original V5 store persists run and replay linkage; the fixed policy adapter extends the original local HTTP checks for no reliable response, without altering original V5 or applying global monkey patches. Diagnostics cite actual event IDs; root cause remains unknown rather than inferred. Each policy response is real and its restricted JSON fields are checked against fixed independent expectations. Export is a fixed synthetic scenario with expected status/fingerprint. It includes the selected local endpoint, not raw responses, traces, database, credentials, or user data. Verify offline against separately held selected-record ID, canonical SHA-256, status/fingerprint, and fixed case. The UI pretty-formats JSON; canonical-content SHA is not the raw-browser-byte SHA. Preserve external anchors separately from the file.

```powershell
python scripts/verify_policy_export.py <package.json> --case historical-procedure --expected-record-id <record-id> --expected-sha256 <canonical-sha> --expected-status INDETERMINATE --expected-fingerprint-json '[]'
python scripts/replay_policy_export.py <package.json> --policy <exact-policy-checkout> --out workbench-data/standalone-new --case historical-procedure --state outage --expected-record-id <record-id> --expected-sha256 <canonical-sha> --expected-status INDETERMINATE --expected-fingerprint-json '[]'
python -m pytest -q scripts/test_policy_workbench.py
python -m pytest -q
cd platform
python -m pytest -q
```

For the wrong-checker-control package use `--case historical-amount --wrong-checker-control --state healthy` and its externally confirmed VIOLATION status and fingerprint. Replay uses a new owned actual Policy process, then deliberately stops it if the requested state is outage; it never contacts the original recorded port blindly. The verified status requires the expected event outcome as well as status and fingerprint. A separate final report records actual tests and negatives, not assumed results.

```mermaid
flowchart LR
  A[Fixed test cases and independent expected fields] --> B[Isolated Policy workbench]
  B --> C[Original V5 HTTP adapter plus local transport handling]
  C --> D[Real offline Policy FastAPI pinned commit]
  D --> C
  C --> E[Original V5 SQLite run and event evidence]
  E --> F[Actual diagnosis and replay]
  F --> G[Bound fixed synthetic package]
  G --> H[Independent offline verifier plus external anchors]
  E --> I[Same trace status-only and semantic checks]
```

**Limits.** Only five local synthetic policy cases, one deliberate checker mismatch and one actual service outage/restart. Replay package and SQLite are trusted local development artifacts, not cryptographic signatures or live policy attestations. No comparison of commercial systems, no production reliability, no live eligibility, no generalized Agent behavior, no broad detection-rate conclusion. Correct unknown/refusal is a pass, not a fault. Linux and actual Windows symlink runtime remain unverified; earlier registered platform limits remain. Existing demo services remain untouched; rollback is the original base commit.

## Accepted local integration evidence

The final source candidate passed independent review and an exact fresh LF Windows checkout: 69 original V5 tests, 218 existing platform tests, 14 new fixed-policy tests (zero failures/errors/skips), Python compile and generated-page Node syntax. A separate CRLF checkout passed 14 new tests and one canonical-source-manifest test only; the existing root raw fixture requires an LF checkout for full platform verification. All 33 pinned V5 Python sources, their Git blobs, and the three LF raw fixture hashes remained unchanged.

Five actual offline policy consultations satisfied 21 independently specified field checks; correct safety refusals passed as expected. A deliberately wrong checker assertion yielded a violation, not a policy bug. Physical termination of the isolated policy app produced no HTTP response (INDETERMINATE); its replay reproduced the transport failure, and a new owned process recovered. The same one-request trace was evaluated under status-only and semantic contracts. No superiority on real cases or general detection-rate claim. Twenty real Edge checks, three real downloads, 20 persisted run records independently cross-checked, six successful verifier/replay CLI operations and one expected healthy-vs-outage nonmatch (exit 1). Previous V5 browser normal/fault and download also passed; separate target-checkout and restart safety checks passed.

Negative iterations were retained locally. The original V5 transport checker and custom sample UI had real failure cases. An attempted direct source edit and automatic CRLF root fixture conversion violated the frozen platform gate (207/218) and was rejected; the accepted version has a separate entrypoint, exact original source, and LF raw fixture. The initial fixed-case implementation shared a mutable fixture, initially wrong JSON bool/integer equality, an early browser script syntax issue and late-selection/download UI integrity issues; each was repaired and actually rechecked. Local private runtime proof, databases, screenshots, and logs are intentionally not committed. The externally supplied exact policy app and fixed synthetic questions are the controlled scope.
