# Reproducing a real PocketBase regression with Agent Test Replay

**Known historical upstream issue, not newly discovered:** [PocketBase #4704](https://github.com/pocketbase/pocketbase/discussions/4704). PocketBase is a real SQLite-backed REST application, not the replay project's synthetic HTTP mock. The maintainer identified an escaped literal-percent contains-search wrapping problem and [v0.22.8](https://github.com/pocketbase/pocketbase/releases/tag/v0.22.8) records the fix. The [v0.22.7](https://github.com/pocketbase/pocketbase/releases/tag/v0.22.7) and v0.22.8 release tags contain MIT-licensed source; see [license](https://github.com/pocketbase/pocketbase/blob/8264ead4debff819275b3625679a6627abafb636/LICENSE.md). The archived upstream repository and these historical releases are not current deployment recommendations. No upstream issue submission or external service testing occurred.

## Actual result

Two officially released unmodified Windows x64 binaries, with separate new local SQLite databases, the same five invented product codes and exactly the same preregistered queries. For each version, unprivileged list calls return only `code` fields and count. The first result and its repeat each make one real GET. The setup and independent before/after fixture reads are separate from the comparison budget.

| Fixed query | Expected result count | v0.22.7 actual | v0.22.8 actual |
|---|---:|---|---|
| escaped literal `%` contains (`code ~ 'code\%'`) | 3 | HTTP 200, **1 / VIOLATION** | HTTP 200, **3 / PASSED** |
| explicit wildcard control (`code ~ '%code\%%'`) | 3 | 3 / PASSED | 3 / PASSED |
| ordinary contains (`code ~ 'code'`) | 4 | 4 / PASSED | 4 / PASSED |
| exact equality (`code = 'code%'`) | 1 | 1 / PASSED | 1 / PASSED |
| no-match control (`code ~ 'neverfound'`) | 0 | 0 / PASSED | 0 / PASSED |

Actual older escaped case returned only `code%`. The same query on the fixed release returned `before-code%`, `code%`, and `pre-code%tail` in deterministic code order. The two-contract fingerprint was `ordered-codes|list`, `total-items|list`; it reproduced on a repeat. All ten primary and ten repeat requests were actual HTTP 200s, and all ten repeat results matched observed codes, count, HTTP, status and fingerprint. The eight control pairs (four controls per version) remained passing. A status-only baseline evaluated the same response trace, so it accepted all ten primary responses; the fixed semantic contract identified the one known wrong result. This is **one preregistered release regression and not a general detection-rate benchmark, a novel finding or evidence of superiority over other products**.

The source comparison supplies an upstream explanation: [old wrapping logic](https://github.com/pocketbase/pocketbase/blob/ac76166cb2deb725ab98f92f43a7144127e9e345/tools/search/filter.go) checks any percent character; [fixed logic](https://github.com/pocketbase/pocketbase/blob/8264ead4debff819275b3625679a6627abafb636/tools/search/filter.go) distinguishes unescaped wildcards and [adds a regression test](https://github.com/pocketbase/pocketbase/blob/8264ead4debff819275b3625679a6627abafb636/tools/search/filter_test.go). Other dependencies also changed, so this release-level test is not a controlled single-line causal intervention.

## Exact reproducibility and safety

- Windows x64 Python 3.11+, existing `psutil`, runtime dependencies of Replay. Optional installed Playwright and Microsoft Edge for real browser proof. No model or paid API. Use `git -c core.autocrlf=false clone ...` for Replay so the original byte-pinned V5 fixture is preserved; original platform, V5 and tests remain unchanged.
- Source tags: `ac76166cb2deb725ab98f92f43a7144127e9e345` and `8264ead4debff819275b3625679a6627abafb636`. The actual official release ZIP checksums and extracted executable fingerprints are pinned in the preregistered plan and runner. The two official `checksums.txt` values were independently matched; static `go version -m` reported exact VCS commits, `modified=false`, Windows/AMD64. No third-party executable is shipped with Replay.
- The fetch command only explicitly downloads official pinned assets and verifies exact size/hash and fixed zip members. It never runs or installs them. The study command runs only these two exact local binaries as separately owned processes with explicit loopback HTTP, empty hook/migration/public directories, isolated home/temp and fresh DB. It does not run the updater, use existing data, request real credentials or send setup secrets into Replay. Generated fixture admin is local and ephemeral; measured queries are anonymous GETs. Owned process connection snapshots check local listener and observed remote addresses; not a continuous network/security attestation. Historical versions are for this controlled test only.

```powershell
# From repo root; each --out directory must be new.
python -B scripts/fetch_pocketbase_assets.py --out workbench-data/pb-assets-new
python -B scripts/pocketbase_regression.py --assets workbench-data/pb-assets-new --out workbench-data/pb-study-new
python -B scripts/pocketbase_evidence.py export --study workbench-data/pb-study-new
python -B scripts/pocketbase_independent_check.py --study workbench-data/pb-study-new --out workbench-data/pb-check-new
python -B scripts/pocketbase_browser.py --study workbench-data/pb-study-new --out workbench-data/pb-browser-new --edge <existing-Edge-exe>
python -B scripts/pocketbase_report.py --study workbench-data/pb-study-new
```

Last command serves a read-only temporary loopback report of the **recorded** real runs. It is not a live test execution UI; use the CLI for new real runs. Ctrl+C stops its own report server. The report validates every small package and external anchor against the actual read-only Replay SQLite run/event/parent binding, independently recomputes the entire preregistered release matrix and refuses a coherently changed all-pass local copy despite a true summary flag. Critical fixture and run acceptance are explicit checks even under Python optimization. The standalone verifier requires externally held version, case, selected record ID and canonical file SHA-256 (preserve the separate `external-anchors.json` from the selected trusted record, not the downloaded file). It recomputes fixed expected and observed code/count checks and fingerprints; its integrity guarantee is not a signature or independent raw database attestation against malicious rewriting of all local state.

```powershell
python -B scripts/pocketbase_evidence.py verify <package-file> --version 0.22.7 --case escaped-literal-percent --expected-record <record-id> --expected-sha256 <external-sha>
python -B scripts/pocketbase_evidence.py replay <package-file> --version 0.22.7 --case escaped-literal-percent --expected-record <record-id> --expected-sha256 <external-sha> --assets workbench-data/pb-assets-new --out workbench-data/pb-fresh-replay
python -m pytest -q scripts/test_pocketbase_study.py
```

The replay CLI starts a new verified actual release with a fresh synthetic DB and repeats the selected query. Original V5/registered workbench and fixed source hashes are preserved. Local raw databases, generated fixture credentials, logs, screenshots and process state stay out of Git. The exact candidate's final acceptance evidence is indexed separately. The before/after actual comparison is narrowly scoped: five synthetic rows, one known escaped-percent bug, same deterministic query configuration and no general claim of fuzzing effectiveness or production reliability. Linux was not tested.

## Portable cross-release developer evidence

The existing read-only report now derives a compact cross-version result from the complete validated recorded matrix and provides separate **complete evidence JSON** and **independent receipt** downloads. It binds the ten original canonical packages to their existing independent version/case/record/SHA anchors and all 60 original/repeat record/run/event identities. No raw DB, URL, credentials, target executable, upstream source or new execution is in either JSON. The fixed report is about the known historical #4704 query only, not a new discovery or a general release gate.

```powershell
# From actual already-exported/verified study; no target execution or network.
python -B scripts/pocketbase_decision.py export --study <verified-study> --out workbench-data/pb-decision-new
# In another local workspace with source code, verify using independently preserved receipt.
python -B scripts/pocketbase_decision.py verify --bundle <pocketbase-4704-release-decision.json> --receipt <pocketbase-4704-independent-receipt.json>
```

The verifier uses strict canonical bounded JSON (128 KiB bundle, 16 KiB receipt), original singleton business verification and independently preserved ordered anchors; it derives the fixed old 1/3 violation, pinned new 3/3 pass, all eight controls, one GET per case and ten HTTP200 observed packages. Do not derive the receipt from a package you intend to verify; save/confirm it through a trusted independent channel. A receipt is not a signature. The local exporter previously verifies actual original/repeat persisted bindings; the offline aggregate checker can validate the projected `repeat_matched` records and identities but cannot reconstruct raw repeated observations or prove an original DB.

Actual browser/CLI acceptance on a private finalized study copy: `python -B scripts/pocketbase_decision_browser.py --study <verified-study-copy> --out workbench-data/pb-decision-edge --edge <installed-msedge.exe> --port 8918`. Both original report and QA Studio `/study` remain GET-only; no new target run or new model.
