"""Pre-registered, bounded baseline experiment. No simulated model scores."""

import json
import random
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from .agent import TextModel, generate_candidate
from .core import Scenario
from .replay import execute_fresh, load_scenario


SEEDS = (11, 23, 37)
CANDIDATES_PER_SEED = 5
MAX_ACTIONS = 10
MAX_TOTAL_ACTIONS = 50
DEFECTS = {"order-sample": "MISSING_RECONCILIATION", "document-rest": "STALE_WRITE_ACCEPTED"}
SAMPLES = Path(__file__).resolve().parents[2] / "samples"
SAMPLE_FILES = {
    "order-sample": ("late_payment_normal.json", "late_payment_fault.json"),
    "document-rest": ("document_normal.json", "document_fault.json"),
}


def _scenario(target_id: str, faulty: bool) -> Scenario:
    filename = SAMPLE_FILES[target_id][int(faulty)]
    return load_scenario(SAMPLES / filename)


def evaluate(method: str, target_id: str, seed: int, model: TextModel | None = None) -> dict:
    if method not in ("hand", "template", "agent") or target_id not in DEFECTS or seed not in SEEDS:
        raise ValueError("unregistered experiment configuration")
    if method == "agent" and model is None:
        raise ValueError("real agent method requires a model")
    rng = random.Random(seed)
    base = _scenario(target_id, True)
    safe_length = 3 if target_id == "order-sample" else 5
    records = []
    used_actions = 0
    calls = 0
    start = perf_counter()
    for index in range(CANDIDATES_PER_SEED):
        if method == "hand":
            candidate = replace(base, operations=base.operations if index == 0 else base.operations[:safe_length])
        elif method == "template":
            candidate = replace(base, operations=base.operations if rng.randrange(2) == 0 else base.operations[:safe_length])
        else:
            generated = generate_candidate(model, base, max_actions=MAX_ACTIONS, max_calls=2)
            calls += generated.calls
            if generated.scenario is None:
                records.append({"index": index, "valid": False, "reason": list(generated.failures)})
                continue
            candidate = generated.scenario
        if len(candidate.operations) > MAX_ACTIONS or used_actions + len(candidate.operations) > MAX_TOTAL_ACTIONS:
            records.append({"index": index, "valid": False, "reason": "action budget exceeded"})
            continue
        candidate = replace(candidate, scenario_id=f"{target_id}-{method}-{seed}-{index}", seed=seed)
        used_actions += len(candidate.operations)
        try:
            run = execute_fresh(candidate)
        except ValueError as exc:
            records.append({"index": index, "valid": False, "reason": str(exc)})
            continue
        records.append({"index": index, "valid": True, "actions": len(candidate.operations),
                        "status": run.status, "fingerprint": list(run.fingerprint),
                        "detected": any(item.startswith(DEFECTS[target_id] + ":") for item in run.violations)})
    return {"method": method, "target_id": target_id, "seed": seed,
            "candidate_budget": CANDIDATES_PER_SEED, "action_budget": MAX_TOTAL_ACTIONS,
            "actions_used": used_actions, "model_calls": calls,
            "model_id": model.model_id if model else None,
            "elapsed_seconds": perf_counter() - start, "records": records,
            "valid_count": sum(item["valid"] for item in records),
            "detected_defect": any(item.get("detected", False) for item in records)}


def baseline_report() -> dict:
    results = [evaluate(method, target, seed) for target in DEFECTS
               for method in ("hand", "template") for seed in SEEDS]
    controls = []
    for target in DEFECTS:
        for seed in SEEDS:
            run = execute_fresh(replace(_scenario(target, False), seed=seed))
            controls.append({"target_id": target, "seed": seed, "status": run.status,
                             "violations": list(run.violations)})
    return {"protocol_version": 1, "seeds": SEEDS, "candidates_per_seed": CANDIDATES_PER_SEED,
            "max_actions_per_candidate": MAX_ACTIONS, "max_actions_per_seed": MAX_TOTAL_ACTIONS,
            "defects": DEFECTS, "results": results, "normal_controls": controls,
            "agent_results": None, "agent_status": "NOT_RUN_REAL_MODEL"}


def write_baseline(path: str | Path) -> dict:
    report = baseline_report()
    Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def run_real_agent(model: TextModel, ledger_path: str | Path) -> dict:
    """Run bounded generation and diagnosis trials for both registered targets."""
    from .agent import diagnose
    results = []
    for target in DEFECTS:
        for seed in SEEDS:
            for index in range(CANDIDATES_PER_SEED):
                base = replace(_scenario(target, True), seed=seed,
                               scenario_id=f"{target}-agent-{seed}-{index}")
                generated = generate_candidate(model, base, max_actions=MAX_ACTIONS, max_calls=1)
                item = {"target_id": target, "seed": seed, "candidate": index,
                        "valid": generated.scenario is not None, "generation_calls": generated.calls,
                        "generation_failures": list(generated.failures)}
                if generated.scenario is not None:
                    run = execute_fresh(generated.scenario)
                    item.update({"status": run.status, "violations": list(run.violations),
                                 "fingerprint": list(run.fingerprint),
                                 "detected": any(v.startswith(DEFECTS[target] + ":") for v in run.violations)})
                    if run.status == "VIOLATION":
                        diagnosis = diagnose(model, run)
                        item["diagnosis"] = {
                            "unknown": diagnosis.unknown,
                            "constraint_id": diagnosis.constraint_id,
                            "failed_operation_id": diagnosis.failed_operation_id,
                            "event_ids": list(diagnosis.event_ids),
                            "root_cause": diagnosis.root_cause,
                            "missing_evidence": diagnosis.missing_evidence,
                        }
                results.append(item)
    return {"protocol_version": 1, "model_id": model.model_id, "seeds": SEEDS,
            "candidates_per_seed": CANDIDATES_PER_SEED, "results": results,
            "calls": model.calls, "input_tokens": model.input_tokens,
            "output_tokens": model.output_tokens, "cost_yuan": model.cost_yuan,
            "usage_ledger": str(ledger_path)}
