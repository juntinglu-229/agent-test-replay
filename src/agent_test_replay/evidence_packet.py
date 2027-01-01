def fingerprint(x):
    if not isinstance(x, list) or not all(isinstance(s, str) and s.strip() for s in x):
        return None
    return tuple(x)

def _rid(run):
    rid = run.get("run_id") if isinstance(run, dict) else None
    return rid if isinstance(rid, str) and rid.strip() and rid == rid.strip() else None

def _valid(run):
    if not isinstance(run, dict):
        return None, "run must be a dict"
    rid = _rid(run)
    if rid is None:
        return None, "run_id must be a nonempty string"
    status = run.get("status")
    if not isinstance(status, str) or status not in ("PASSED", "VIOLATION"):   
        return None, "status must be PASSED or VIOLATION"
    fp = fingerprint(run.get("fingerprint"))
    if fp is None:
        return None, "fingerprint must be a list of nonempty strings"
    if (status == "PASSED" and fp) or (status == "VIOLATION" and not fp):
        return None, "status/fingerprint contradiction"
    return (rid, status, fp), ""

def compare_runs(a, b=None):
    oid, rid = _rid(a), _rid(b)
    if b is None:
        info, why = _valid(a)
        if info is None:
            return {"state": "invalid", "reason": why, "original_id": oid, "replay_id": None}
        return {"state": "unknown", "reason": "replay missing", "original_id": oid, "replay_id": None}
    ai, ar = _valid(a)
    if ai is None:
        return {"state": "invalid", "reason": "original: " + ar, "original_id": oid, "replay_id": rid}
    bi, br = _valid(b)
    if bi is None:
        return {"state": "invalid", "reason": "replay: " + br, "original_id": oid, "replay_id": rid}
    aid, ast, afp = ai
    bid, bst, bfp = bi
    if aid == bid:
        return {"state": "invalid", "reason": "run_ids must be distinct", "original_id": oid, "replay_id": rid}
    for k in ('scenario_id', 'target_id', 'adapter_version', 'seed'):
        if k in a and k in b and a[k] != b[k]:
            return {"state":"invalid", "reason":"scenario identity differs: "+k, "original_id":oid, "replay_id":rid}
    computed = ast == bst and afp == bfp
    for run in (b,):
        if "replay_matches" in run:
            claim = run["replay_matches"]
            if not isinstance(claim, bool):
                return {"state": "invalid", "reason": "replay_matches must be a bool", "original_id": oid, "replay_id": rid}
            if claim != computed:
                return {"state": "invalid", "reason": "replay_matches conflicts with computed comparison", "original_id": oid, "replay_id": rid}
    if computed:
        return {"state": "match", "reason": "status and ordered fingerprint match", "original_id": oid, "replay_id": rid}
    return {"state": "mismatch", "reason": "status or ordered fingerprint differs", "original_id": oid, "replay_id": rid}
def summarize_shrink(original, shrunk=None):
    a, why = _valid(original)
    if a is None: return {"state":"invalid","reason":why}
    if shrunk is None: return {"state":"unknown","reason":"shrink missing"}
    if not isinstance(shrunk,dict) or _rid(shrunk) is None or _rid(shrunk)==a[0] or shrunk.get("status")!="REDUCED":
        return {"state":"invalid","reason":"invalid shrink record"}
    for k in ("target_id","adapter_version","seed"):
        if k in original and k in shrunk and original[k] != shrunk[k]:
            return {"state":"invalid","reason":"shrink identity differs: "+k}
    fp=fingerprint(shrunk.get("fingerprint"))
    if a[1]!="VIOLATION" or fp is None or not fp: return {"state":"invalid","reason":"failure fingerprint required"}
    before=shrunk.get("original_length"); after=shrunk.get("reduced_length"); attempts=shrunk.get("attempt_count"); exhausted=shrunk.get("exhausted")
    if any(type(x) is not int or x<0 for x in (before,after,attempts)) or after>before or type(exhausted) is not bool:
        return {"state":"invalid","reason":"invalid reduction metrics"}
    return {"state":"preserved" if fp==a[2] else "changed","fingerprint_preserved":fp==a[2],"original_length":before,"reduced_length":after,"actually_shortened":after<before,"attempt_count":attempts,"exhausted":exhausted,"shrink_id":_rid(shrunk)}
def build_packet(original, replayed=None, shrunk=None):
    a,why=_valid(original)
    if a is None: return {"schema_version":"1.0","state":"invalid","reason":why}
    steps=original.get("steps");violations=original.get("violations")
    return {"schema_version":"1.0","state":"summary","original":{"run_id":a[0],"status":a[1],"fingerprint":list(a[2]),"step_count":len(steps) if isinstance(steps,list) else None,"constraint_violation_count":len(violations) if isinstance(violations,list) else None},"replay":compare_runs(original,replayed),"shrink":summarize_shrink(original,shrunk)}
