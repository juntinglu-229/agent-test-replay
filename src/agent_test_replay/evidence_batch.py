"""Aggregate explicitly selected evidence packets. Does not infer run lineage."""
from collections import Counter

REPLAY_STATES = ("match", "mismatch", "invalid", "unknown")
SHRINK_STATES = ("preserved", "changed", "invalid", "unknown")

def _id(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and len(value) <= 256

def _count(value):
    return type(value) is int and value >= 0

def _packet(packet):
    if not isinstance(packet, dict) or packet.get("schema_version") != "1.0":
        return None
    if packet.get("state") != "summary":
        return None
    original, replay, shrink = (packet.get(k) for k in ("original", "replay", "shrink"))
    if not all(isinstance(x, dict) for x in (original, replay, shrink)):
        return None
    oid, status, fp = (original.get(k) for k in ("run_id", "status", "fingerprint"))
    if not _id(oid) or status not in ("PASSED", "VIOLATION") or not isinstance(fp, list):
        return None
    if any(not isinstance(x, str) or not x.strip() for x in fp) or (status == "PASSED") != (not fp):
        return None
    if any(original.get(k) is not None and not _count(original[k]) for k in ("step_count", "constraint_violation_count")):
        return None
    rs, rid, roid = (replay.get(k) for k in ("state", "replay_id", "original_id"))
    if rs not in REPLAY_STATES or roid != oid or (rid is not None and not _id(rid)):
        return None
    if rs in ("match", "mismatch") and (not _id(rid) or rid == oid):
        return None
    if rs == "unknown" and rid is not None:
        return None
    ss = shrink.get("state")
    if ss not in SHRINK_STATES:
        return None
    result = {"original_id": oid, "original_status": status, "fingerprint_count": len(fp),
              "replay_id": rid, "replay_state": rs, "shrink_state": ss, "shrink_id": None,
              "actually_shortened": None, "original_length": None, "reduced_length": None}
    if ss in ("preserved", "changed"):
        sid, before, after, short, preserved, attempts, exhausted = (
            shrink.get(k) for k in ("shrink_id", "original_length", "reduced_length", "actually_shortened",
                                    "fingerprint_preserved", "attempt_count", "exhausted"))
        if (status != "VIOLATION" or not _id(sid) or sid == oid or sid == rid or
            not all(_count(x) for x in (before, after, attempts)) or after > before or
            type(short) is not bool or short != (after < before) or
            type(preserved) is not bool or preserved != (ss == "preserved") or type(exhausted) is not bool):
            return None
        result.update(shrink_id=sid, original_length=before, reduced_length=after, actually_shortened=short)
    return result

def summarize_batch(rows):
    top_valid = isinstance(rows, list)
    rows = rows if top_valid else []
    id_counts = Counter(r["case_id"] for r in rows if isinstance(r, dict) and _id(r.get("case_id")))
    duplicates = sorted(k for k, n in id_counts.items() if n > 1)
    cases = []
    exclusions = {"duplicate_case_ids": duplicates, "duplicate_rows": 0, "malformed_rows": 0, "invalid_packets": 0}
    rc = dict.fromkeys(REPLAY_STATES, 0)
    sc = dict.fromkeys(SHRINK_STATES, 0)
    shortened = 0
    for row in rows:
        if not isinstance(row, dict) or not _id(row.get("case_id")):
            exclusions["malformed_rows"] += 1
            continue
        cid = row["case_id"]
        if id_counts[cid] > 1:
            exclusions["duplicate_rows"] += 1
            continue
        packet = _packet(row.get("packet"))
        if packet is None:
            exclusions["invalid_packets"] += 1
            cases.append({"case_id": cid, "status": "invalid", "reason": "malformed_or_invalid_packet"})
            continue
        rc[packet["replay_state"]] += 1
        sc[packet["shrink_state"]] += 1
        shortened += int(packet["actually_shortened"] is True)
        cases.append({"case_id": cid, "status": "ok", **packet})
    denom = rc["match"] + rc["mismatch"]
    valid = sum(rc.values())
    return {"schema_version": "1.0", "input_valid": top_valid, "cases": cases, "exclusions": exclusions,
            "coverage": {"total_rows": len(rows), "valid_cases": valid, "excluded_rows": len(rows) - valid,
                         "replay_comparable": denom, "replay_coverage": denom / valid if valid else None},
            "counts": {"replay": rc, "shrink": sc, "actually_shortened": shortened,
                       "no_change_shrink": sc["preserved"] + sc["changed"] - shortened},
            "match_rate": rc["match"] / denom if denom else None}
