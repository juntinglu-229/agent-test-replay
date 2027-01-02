# Paired QA comparison

The QA Studio can now compare two **completed, independently bound local records**. It does not start either run again. The separate existing replay, individual downloads and recorded PocketBase historical version report remain available.

## User flow

1. Run a synthetic order with capacity 8, quantity 3 in normal mode, and then repeat the configured inputs in deliberate duplicate-side-effect mode.
2. In **运行对照**, choose the first as reference A and the second as candidate B. The comparison shows the actual independent QA outcome and expected/observed fields, plus directed added/removed fingerprints. The controlled fault comparison is not a claim of root cause or of a newly discovered production defect.
3. Select another completed execution with identical inputs/mode for a same-condition repeat. Mixed target, identical run ID, capacity/quantity changes or different fixed policy scenario/expected checker are refused.
4. Download the paired evidence. Independently preserve the three receipt hashes shown in the collapsed details (whole pair, ordered A anchor, ordered B anchor). The original single evidence packages remain byte-for-byte inside the pair.
5. Verify offline with the command displayed in the selected receipt:

```powershell
python scripts/qa_compare.py qa-compare-<prefix>.json --expected-pair-sha256 <whole-pair> --expected-left-anchor-sha256 <A-anchor> --expected-right-anchor-sha256 <B-anchor>
```

The verifier checks the exact bounded canonical pair bytes, both ordered independently preserved anchors, original registered/policy package verifiers and the full recomputed projection. It rejects altered/rehashed comparison values, a swapped or older selected run and differing conditions. It does not restart any target or access the network.

## Distinct evidence boundaries

Registered local synthetic pairs use the original fully verified business/QA execution projection (unit count, availability, receipt reuse, order/ledger totals when applicable, task/attempt/effect and stale-fence outcomes). Only target/mode/schema/capacity/request quantity and fixed registered contract govern pair eligibility. Normal versus deliberate fault is a one-variable test contrast.

Policy pairs accept only an identical fixed logical preset, including the checker control. The original policy package contains the exact fixed scenario, observed checker status/fingerprint and source record ID, **not the full original HTTP response**. The paired report selects only allowlisted finite fields and outcome from the locally bound persisted actual record, includes its source-record SHA and a separate projection hash in the externally preserved anchor, independently recomputes typed fixed constraints, and explicitly marks missing observations/transport errors as unknown. It cannot independently establish a raw HTTP signature without the omitted source database; the anchor is unsigned local evidence. Arbitrary or unsupported observed values are rejected rather than exposed. Receipt hashes must be obtained independently of the report file being checked.

An unknown/indeterminate side is not proof that a fault appeared/disappeared. The report does not assert root cause or stability from one comparison and is not an arbitrary external service, public security audit or production reliability guarantee.

## Reproduce

From an existing QA Studio checkout and separate local data directory:

```powershell
python -B scripts/qa_console.py --out workbench-data/qa-compare --port 8896
python -B -m pytest scripts/test_qa_compare.py
python -B scripts/qa_compare_browser.py --policy <dedicated-clean-pinned-policy-checkout> --out workbench-data/qa-compare-edge --edge <msedge-executable>
```

The latter performs actual Windows Edge user actions against an owned separate local server. See [QA Studio](QA-CONSOLE.md) for optional actual fixed historical policy target setup and the [recorded PocketBase study](POCKETBASE-REGRESSION.md). Existing 8893/8894/8895 are not replaced by this independent example. No model or external calls, no arbitrary target/command, no raw DB/log export, no production signature.
