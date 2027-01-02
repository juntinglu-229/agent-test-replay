# Replay QA Studio: local product console

This independent Chinese-first product entry combines two **registered synthetic business recovery targets**, one actual fixed offline-policy application, and the read-only real historical PocketBase experiment. It does not replace or modify the existing V5, registered workbench (8893), or policy workbench (8894).

## Start in Windows PowerShell

From a repository checkout with the existing test/development requirements installed:

```powershell
python -B scripts/qa_console.py --out workbench-data/qa-studio --port 8895
```

Open http://127.0.0.1:8895/ in your browser. Stop the foreground process using Ctrl+C. Reuse the same console directory to reopen history; the directory must initially be empty. Do not point the server at an old workbench directory. Only its own synthetic jobs and child policy process are managed. An OS-local directory lock prevents simultaneous consoles from owning the same data, including across shutdown while accepted HTTP handlers and policy tasks drain. Local socket/header/body reads are bounded; requests reaching the write boundary after shutdown begins are rejected. The lock file remains; the operating system releases ownership when its handle or owning process exits. Windows is verified; POSIX lock implementation is not independently verified. The tool does not auto-install dependencies or launch a persistent production service.

The two synthetic targets work without extra target checkout. Optional actual offline target: prepare a separate **exact clean** checkout of [policy-agent 0a1a231](https://github.com/juntinglu-229/policy-agent/commit/0a1a231d248f9160934d884ed0722d0d5379fb40), without untracked/ignored files or .env; add `--policy <path-to-dedicated-clean-checkout>`. The console starts its own loopback application and uses only fixed synthetic consultation inputs. It does not access the original live application, claim current-policy eligibility, or use a paid model. If no checkout is supplied or verified usable, the target is visibly disabled.

Optional recorded PocketBase report: create the verified local study exactly as [documented](POCKETBASE-REGRESSION.md), then add `--study <path-to-study-directory>`. The app revalidates the ten original/repeat evidence packages against persisted Replay evidence before displaying or downloading them. It does not rerun PocketBase, expose target management or infer unknown failures.

## Three-minute demo

1. Select reservation, normal idempotent case, run. A true crash/recovery job reports independent QA PASS and expected 3 = actual 3; expand the task timeline and download.
2. Select order inventory, deliberately duplicated side effect. Actual independent QA blocks with expected 3 vs actual 6. This is a controlled fault injection, not an unknown production defect.
3. Select policy missing purchase year. Actual application response is an appropriate safe refusal; the contract passes. Select deliberate wrong expected amount: the checker reports VIOLATION, not an application defect.
4. Pick history (no new execution), replay a selected complete verified record (new isolated synthetic job or fresh real policy query), and download independently verifiable evidence. Expand details for exact offline verifier command. If configured, open PocketBase real historical known issue #4704 contrast (0.22.7 wrong 1/3; fixed 0.22.8 correct 3/3, both HTTP200).

## Architecture and safety

Browser `qa_console.html/js` -> fixed loopback HTTP facade `qa_console.py` -> durable existing RegisteredJobQueue or fixed strict-json Policy adapter/V5Store -> current run projection and bound export. A separate local SQLite request binding prevents cross-engine request reuse; server checks record/result binding. No arbitrary URLs, uploaded commands, arbitrary targets, external model or real business data. Local Host and same-origin browser writes, bounded JSON, strict fields and finite config, 32-hex request identities. The UI checks current response identity and configuration; late responses do not replace newer views. An uncertain submission can be retried with the same identity rather than creating a new job. Current/recorded history and normal/device/error cases are distinguished.

Evidence is local projection integrity with external selected-record anchors, not an authenticated signature, production audit or general AI defect detector. Same-scenario registered replay creates an independent new scope rather than recreating a real order. Policy replay compares a fresh actual response to a fixed historical contract. No nonlocal service testing or broad production superiority claim. Windows verification only; non-Windows UI/hardware, symlink edge cases, external integration/production threat model unverified.

## Reproducible tests

```powershell
python -B -m pytest scripts/test_qa_console.py
python -B scripts/qa_console_browser.py --policy <clean-policy-checkout> --study <verified-pocketbase-study> --out workbench-data/qa-studio-edge --edge <msedge-executable>
```

The latter runs its own isolated real Edge against a fresh local console and downloads actual bound evidence; it never controls the user's personal browser.
