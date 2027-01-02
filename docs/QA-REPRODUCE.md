# Portable registered pair reproduction

This milestone connects a verified two-run handoff to two **new independent** synthetic runs in another local workspace. It reuses the existing registered task queue, independent QA and paired evidence verifier; there is no additional worker or scheduler.

## User flow

1. In an original QA Studio, choose a normal A / deliberately faulty B pair of the same registered target and exact capacity/quantity. Download the paired JSON, independently preserve the whole-pair SHA-256 and ordered A/B anchor SHA-256 values shown in the evidence receipt. For an eligible normal A / faulty B comparison, use the separate **保存独立核验回执** button. The small JSON contains only `schema` (`qa-independent-anchor-receipt-v1`) and the three hashes. Independently confirm and preserve these hashes through a trusted independent channel before handoff; putting both files in the same untrusted delivery is not independent verification. A copied package without the separately preserved anchors is not enough. The receipt is unsigned, not a security-transmission proof. Noneligible comparisons remain downloadable but do not expose the reproduction CTA.
2. In a separate QA Studio data directory, open **导入并复现**. Choose the local JSON (<=256 KiB), separately select the independently preserved receipt JSON (≤1 KiB) or manually enter the three independent hashes. No anchors are extracted from the original pair. Duplicate keys, extra fields, invalid UTF-8/BOM, escaped keys/values and invalid hash strings are rejected locally; the server still checks the complete original pair and anchors. Click **验证并预览（不运行）**. The server revalidates the original two complete registered evidence packages and derived comparison using the existing verifier, then presents only the bounded recipe and actual original fingerprint. There are no new jobs or reproduction records at preview.
3. Explicitly click **开始两次新验证**. The same user submission identity can safely be retried after a lost browser confirmation; two distinct server-generated request identities are durably reserved in the existing global binding database, independently of the reproduction group/recipe record, before submitting to the original registered queue. It will not automatically rerun an already accepted or interrupted run. If a partial submission is shown, use **继续未提交部分**; it only submits missing accepted sides.
4. When both fresh runs have independently validated evidence, compare their actual semantic projection to the original: mode/QA/state, typed business values, exact fingerprint set and attempt/effect counts. A real difference or missing/indeterminate evidence is clearly displayed, not called matched. The new pair opens the existing paired comparison/download, with its own independent anchors and fresh identities.
5. After closing/restarting the same data directory, pick the saved reproduction group. Viewing a group is read-only. No missing task is automatically submitted on boot.

## Boundary

Only two registered local synthetic targets, same fixed schema/capacity/request quantity 1–8, oriented normal A (SUCCEEDED/PASS) and deliberately faulty B (BLOCKED/FAIL + nonempty known fingerprint). No Policy or PocketBase import, arbitrary target URL, command, user workflow, raw database, source path or real customer data. The registered fixed four-task recovery workflow is not arbitrarily minimized.

The local import endpoint has a separate 512 KiB JSON envelope limit; raw paired JSON is capped at 256 KiB, with exact fields, canonical child evidence, duplicate/key/type checks and external ordered anchors. The existing ordinary run/replay body limits stay at 4 KiB. Local Host and same-origin browser writes are enforced. The immutable recipe digest and generated side requests are independently bound in the existing request database; only a whitelist recipe and anchor digests, original limited observations and new identity links are stored. The original uploaded byte package is not persisted by this feature. No external network or paid model is used.

Source proof and fresh proof are local unsigned evidence, not production attestation. A source with a different case or altered/rehashed report and a stale/swapped anchor is refused. A stored corrupt recipe/identity fails closed; local DBs are not cryptographic signatures against arbitrary coordinated disk rewriting. A controlled injected fault is not discovered production root cause. Reproduction equality does not compare run IDs or elapsed time and is not a general reliability claim.

## Reproduce

```powershell
python -B scripts/qa_console.py --out workbench-data/qa-reproduce --port 8897
python -B -m pytest scripts/test_qa_reproduce.py
python -B scripts/qa_reproduce_browser.py --source-pair <actual-pair.json> --source-receipt <separate-receipt.json> --out workbench-data/qa-repro-edge --edge <msedge-executable>
```

The browser acceptance copies only the authorized source two files, acts against a fresh owned loopback destination, deliberately discards one actual accepted POST response as a transport negative control, verifies same-ID retry, independent fresh pair download and actual close/reopen. The test suite also uses controlled queue-full and acceptance-before-mapping interruption hooks with real accepted underlying synthetic jobs; these are not production-load claims. Existing 8893/8894/8895/8896 are not replaced. Windows verification; Linux/production adversarial load not established.
