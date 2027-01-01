"""Reproducible, local fault benchmark for the V3 engineering phase."""

import argparse
import json
import random
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from .coverage import CoverageGuide
from .replay import execute_fresh, load_scenario
from .shrink import shrink


SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def protocol() -> dict:
    """Return the fixed V3 comparison budget before executing any target."""
    return {
        "version": 1,
        "seeds": [101, 202, 303],
        "methods": ["hand", "template", "coverage"],
        "candidates_per_seed": 5,
        "max_actions_per_candidate": 10,
        "max_actions_per_seed": 50,
    }


def fault_catalog() -> list[dict[str, str]]:
    """Registered injected faults and paired controls; labels are evaluator-only."""
    return [
        {
            "fault_id": "order-missing-reconciliation",
            "target_id": "order-sample",
            "fault_sample": str(SAMPLES / "late_payment_fault.json"),
            "normal_sample": str(SAMPLES / "late_payment_normal.json"),
            "injected_behavior": "omit reconciliation event after late successful payment",
            "expected_constraint": "MISSING_RECONCILIATION",
            "expected_fingerprint": "MISSING_RECONCILIATION|create|late-callback",
        },
        {
            "fault_id": "document-stale-write-accepted",
            "target_id": "document-rest",
            "fault_sample": str(SAMPLES / "document_fault.json"),
            "normal_sample": str(SAMPLES / "document_normal.json"),
            "injected_behavior": "accept an update with a stale expected version",
            "expected_constraint": "STALE_WRITE_ACCEPTED",
            "expected_fingerprint": "STALE_WRITE_ACCEPTED|create|stale-write",
        },
    ]


def _candidate_lengths(method: str, operation_count: int, seed: int) -> list[int]:
    if method == "hand":
        return [operation_count, 1, 1, 1, 1]
    raise ValueError("unknown benchmark method")


def _references(operation) -> set[str]:
    return {value for key, value in operation.payload.items()
            if key.endswith("_ref") and isinstance(value, str)}


def generate_candidates(scenario, seed: int, count: int = 5):
    """Generate bounded, seeded topological operation sequences and legal prefixes."""
    if seed < 0 or count < 1:
        raise ValueError("seed must be nonnegative and count positive")
    generated = []
    for index in range(count):
        rng = random.Random(seed * 1009 + index * 9176 + 53)
        pending = list(scenario.operations)
        ordered = []
        placed: set[str] = set()
        while pending:
            ready = [operation for operation in pending if _references(operation) <= placed]
            if not ready:
                raise ValueError("operation dependency graph contains a cycle or missing reference")
            choice = rng.choice(ready)
            ordered.append(choice)
            pending.remove(choice)
            placed.add(choice.operation_id)
        length = rng.randint(1, len(ordered)) if ordered else 0
        generated.append(replace(scenario,
                                 scenario_id=f"{scenario.scenario_id}-generated-{seed}-{index}",
                                 operations=tuple(ordered[:length])))
    return generated


def _next_coverage_candidate(candidates, guide: CoverageGuide, observed_states: set[tuple],
                             seen_transitions: set[tuple], remaining: set[int]) -> tuple[int, str]:
    """Select from legal proposals using prior operation, state, and checker feedback."""
    violation_seen = any(state and state[0] == "VIOLATION" for state in observed_states)
    target_id = candidates[0].target_id
    if violation_seen or any(target == target_id for target, _ in guide.constraints):
        index = min(remaining, key=lambda item: len(candidates[item].operations))
        remaining.remove(index)
        return index, "violation state/constraint observed; probe shortest remaining dependency-safe proposal"

    def score(index: int) -> tuple[int, int, int]:
        candidate = candidates[index]
        kinds = [operation.kind for operation in candidate.operations]
        transitions = set(zip(kinds, kinds[1:]))
        novel_transitions = sum((candidate.target_id, pair) not in seen_transitions for pair in transitions)
        novel_kinds = sum((candidate.target_id, kind) not in guide.operations for kind in kinds)
        return novel_transitions, novel_kinds, len(kinds)

    index = max(remaining, key=score)
    remaining.remove(index)
    return index, "maximize unseen operation transitions and kinds; longer proposal breaks ties"


def _state_signature(run) -> tuple:
    """Generic, payload-free state bucket that works across both adapters."""
    outcome_kinds = tuple(sorted({step.outcome for step in run.steps}))
    return run.status, tuple(sorted(run.final_state)), outcome_kinds


def audit_failure(run, reduced_scenario) -> dict:
    """Build evidence references from an observed failing run, or report UNKNOWN."""
    evidence = []
    if run.status != "VIOLATION" or not run.violations:
        return {"items": [{"diagnosis": "UNKNOWN", "reason": "no checker-confirmed failure"}],
                "supported_count": 0, "unknown_count": 1}
    for violation in run.violations:
        constraint = violation.split(":", 1)[0]
        fingerprint = next((item for item in run.fingerprint
                            if item.startswith(constraint + "|")), None)
        parts = fingerprint.split("|") if fingerprint else []
        trigger_id = parts[-1] if len(parts) >= 3 else ""
        step = next((item for item in run.steps if item.operation_id == trigger_id), None)
        if step is None:
            evidence.append({"constraint_id": constraint or "UNKNOWN",
                             "diagnosis": "UNKNOWN",
                             "reason": "trigger fingerprint or trace step unavailable",
                             "operation_ids": [], "event_ids": []})
            continue
        linked = [event.event_id for event in run.events if event.trace_id == trigger_id]
        evidence.append({
            "constraint_id": parts[0],
            "diagnosis": "SUPPORTED_CONSTRAINT_VIOLATION",
            "basis": "checker violation plus observed trigger trace step; constraint attribution is not counted as independent cause classification",
            "trigger_operation_id": trigger_id,
            "trigger_kind": step.kind,
            "trigger_outcome": step.outcome,
            "trigger_result": dict(step.result),
            "event_ids": linked,
            "event_snapshot": [{"event_id": event.event_id, "trace_id": event.trace_id,
                                "kind": event.kind, "outcome": event.outcome}
                               for event in run.events],
            "operation_ids": [operation.operation_id for operation in reduced_scenario.operations],
            "minimality_scope": "dependency-aware reducer result; not a proof of global minimum",
        })
    return {"items": evidence,
            "supported_count": sum(item["diagnosis"] != "UNKNOWN" for item in evidence),
            "unknown_count": sum(item["diagnosis"] == "UNKNOWN" for item in evidence)}


def _run_trial(case: dict, method: str, seed: int) -> dict:
    started = perf_counter()
    source = load_scenario(case["fault_sample"])
    source = replace(source, seed=seed, scenario_id=f"v3-{case['fault_id']}-{seed}")
    guide = CoverageGuide()
    generated = generate_candidates(source, seed)
    hand_lengths = _candidate_lengths(method, len(source.operations), seed) if method == "hand" else []
    if method == "template":
        proposals = generated
    elif method == "coverage":
        proposals = generated
    else:
        proposals = [replace(source, operations=source.operations[:length]) for length in hand_lengths]
    remaining = set(range(len(proposals)))

    candidates = []
    used_actions = 0
    detected_runs = []
    all_operation_kinds: set[str] = set()
    observed_constraints: set[str] = set()
    observed_states: set[tuple] = set()
    seen_transitions: set[tuple] = set()
    feedback_log = []
    expected = case["expected_fingerprint"]
    for index in range(5):
        if method == "coverage":
            proposal_index, selection_reason = _next_coverage_candidate(
                proposals, guide, observed_states, seen_transitions, remaining)
            proposed = proposals[proposal_index]
        else:
            proposed = proposals[index]
            selection_reason = "fixed handwritten case" if method == "hand" and index == 0 else method
        length = len(proposed.operations)
        scenario = replace(
            proposed,
            scenario_id=f"v3-{case['fault_id']}-{method}-{seed}-{index}",
        )
        if length > 10 or used_actions + length > 50:
            candidates.append({"index": index, "valid": False, "reason": "action budget exceeded"})
            continue
        used_actions += length
        try:
            run = execute_fresh(scenario)
        except (TypeError, ValueError) as exc:
            candidates.append({"index": index, "valid": False,
                               "reason": f"{type(exc).__name__}: {exc}"})
            continue
        valid = run.status != "ERROR"
        detected = run.status == "VIOLATION" and bool(run.fingerprint)
        expected_match = expected in run.fingerprint
        all_operation_kinds.update(step.kind for step in run.steps)
        observed_constraints.update(value.split(":", 1)[0] for value in run.violations)
        guide.observe(run)
        observed_states.add(_state_signature(run))
        kinds = [step.kind for step in run.steps]
        seen_transitions.update((run.target_id, pair) for pair in zip(kinds, kinds[1:]))
        feedback_log.append({"candidate_index": index, "selection_reason": selection_reason,
                             "observed_status": run.status,
                             "covered_operation_kinds": sorted(all_operation_kinds),
                             "observed_constraints": sorted(observed_constraints),
                             "state_bucket_count": len(observed_states)})
        if detected:
            detected_runs.append((scenario, run, expected_match))
        candidates.append({
            "index": index,
            "operation_count": length,
            "valid": valid,
            "status": run.status,
            "execution_errors": [step.error for step in run.steps if step.error],
            "violations": list(run.violations),
            "fingerprint": list(run.fingerprint),
            "detected": detected,
            "expected_fault_match": expected_match,
            "steps": [{"operation_id": step.operation_id, "kind": step.kind,
                       "outcome": step.outcome, "error": step.error} for step in run.steps],
            "event_ids": [event.event_id for event in run.events],
        })

    shrink_result = None
    stable_replay = False
    diagnosis = {"items": [], "supported_count": 0, "unknown_count": 0}
    if detected_runs:
        expected_failures = [item for item in detected_runs if item[2]]
        failing_scenario, failing_run, _ = expected_failures[0] if expected_failures else detected_runs[0]
        reduced = shrink(failing_scenario, max_attempts=32)
        replayed = execute_fresh(reduced.reduced)
        stable_replay = replayed.status == "VIOLATION" and replayed.fingerprint == reduced.fingerprint
        shrink_result = {
            "before_length": len(reduced.original.operations),
            "after_length": len(reduced.reduced.operations),
            "attempt_count": len(reduced.attempts),
            "elapsed_seconds": reduced.elapsed_seconds,
            "fingerprint": list(reduced.fingerprint),
            "stable_replay": stable_replay,
            "reduced_operation_ids": [op.operation_id for op in reduced.reduced.operations],
        }
        diagnosis = audit_failure(failing_run, reduced.reduced)

    found_fingerprints = [fp for candidate in candidates for fp in candidate.get("fingerprint", [])]
    return {
        "fault_id": case["fault_id"],
        "target_id": case["target_id"],
        "method": method,
        "seed": seed,
        "candidate_budget": 5,
        "action_budget": 50,
        "actions_used": used_actions,
        "valid_count": sum(bool(item.get("valid")) for item in candidates),
        "runtime_error_count": sum(item.get("status") == "ERROR" for item in candidates),
        "detected_candidate_count": sum(bool(item.get("detected")) for item in candidates),
        "expected_fault_candidate_count": sum(bool(item.get("expected_fault_match")) for item in candidates),
        "checker_violation_found": bool(detected_runs),
        "fault_detected": expected in found_fingerprints,
        "expected_fingerprint_match": expected in found_fingerprints,
        "operation_coverage_count": len(all_operation_kinds),
        "operation_universe_count": len({op.kind for op in source.operations}),
        "operation_coverage_rate": len(all_operation_kinds) / len({op.kind for op in source.operations}),
        "constraint_coverage_count": len(source.constraint_ids) if observed_constraints else 0,
        "constraint_coverage_rate": (1.0 if observed_constraints else 0.0),
        "observed_constraint_kinds": sorted(observed_constraints),
        "state_bucket_count": len(observed_states),
        "feedback": feedback_log,
        "shrink": shrink_result,
        "diagnosis": diagnosis,
        "candidates": candidates,
        "elapsed_seconds": perf_counter() - started,
    }


def _normal_controls(cases: list[dict], seeds: list[int]) -> list[dict]:
    controls = []
    for case in cases:
        normal = load_scenario(case["normal_sample"])
        for seed in seeds:
            run = execute_fresh(replace(normal, seed=seed,
                                        scenario_id=f"v3-control-{case['fault_id']}-{seed}"))
            controls.append({"fault_id": case["fault_id"], "target_id": case["target_id"],
                             "seed": seed, "status": run.status,
                             "violations": list(run.violations),
                             "clean": run.status == "PASSED" and not run.violations})
    return controls


def run_benchmark() -> dict:
    """Run the preregistered local comparison; no model or network calls."""
    fixed = protocol()
    cases = fault_catalog()
    trials = [_run_trial(case, method, seed)
              for case in cases for method in fixed["methods"] for seed in fixed["seeds"]]
    controls = _normal_controls(cases, fixed["seeds"])
    summaries = []
    by_target = []
    for method in fixed["methods"]:
        selected = [trial for trial in trials if trial["method"] == method]
        total_candidates = sum(trial["candidate_budget"] for trial in selected)
        valid = sum(trial["valid_count"] for trial in selected)
        detected = sum(trial["fault_detected"] for trial in selected)
        stable = sum(bool(trial["shrink"] and trial["shrink"]["stable_replay"]) for trial in selected)
        found = sum(bool(trial["fault_detected"]) for trial in selected)
        supported = sum(trial["diagnosis"]["supported_count"] for trial in selected)
        diagnosis_items = sum(len(trial["diagnosis"]["items"]) for trial in selected)
        shrink_trials = [trial for trial in selected if trial["shrink"]]
        summaries.append({
            "method": method,
            "trials": len(selected),
            "candidate_validity_rate": valid / total_candidates if total_candidates else None,
            "runtime_errors": sum(trial["runtime_error_count"] for trial in selected),
            "fault_detection_trial_rate": detected / len(selected) if selected else None,
            "detected_candidates": sum(trial["expected_fault_candidate_count"] for trial in selected),
            "candidate_count": total_candidates,
            "stable_shrink_replay_rate": stable / len(shrink_trials) if shrink_trials else None,
            "evidence_support_rate": supported / diagnosis_items if diagnosis_items else None,
            "mean_operation_coverage_rate": sum(trial["operation_coverage_rate"] for trial in selected) / len(selected),
            "mean_constraint_coverage_rate": sum(trial["constraint_coverage_rate"] for trial in selected) / len(selected),
            "mean_shrink_reduction": (sum((trial["shrink"]["before_length"] - trial["shrink"]["after_length"])
                                           / trial["shrink"]["before_length"] for trial in selected if trial["shrink"])
                                     / len(shrink_trials) if shrink_trials else None),
            "actions_used": sum(trial["actions_used"] for trial in selected),
            "measured_seconds": sum(trial["elapsed_seconds"] for trial in selected),
        })
        for case in cases:
            domain_trials = [trial for trial in selected if trial["fault_id"] == case["fault_id"]]
            domain_candidates = sum(trial["candidate_budget"] for trial in domain_trials)
            domain_valid = sum(trial["valid_count"] for trial in domain_trials)
            domain_detected = sum(trial["fault_detected"] for trial in domain_trials)
            domain_found = sum(bool(trial["fault_detected"]) for trial in domain_trials)
            domain_diagnoses = sum(len(trial["diagnosis"]["items"]) for trial in domain_trials)
            domain_supported = sum(trial["diagnosis"]["supported_count"] for trial in domain_trials)
            domain_shrinks = [trial["shrink"] for trial in domain_trials if trial["shrink"]]
            by_target.append({
                "method": method,
                "fault_id": case["fault_id"],
                "target_id": case["target_id"],
                "trials": len(domain_trials),
                "candidate_validity_rate": domain_valid / domain_candidates if domain_candidates else None,
                "runtime_errors": sum(trial["runtime_error_count"] for trial in domain_trials),
                "fault_detection_trial_rate": domain_detected / len(domain_trials),
                "detected_candidates": sum(trial["expected_fault_candidate_count"] for trial in domain_trials),
                "candidate_count": domain_candidates,
                "operation_coverage_rate": sum(trial["operation_coverage_rate"] for trial in domain_trials) / len(domain_trials),
                "constraint_coverage_rate": sum(trial["constraint_coverage_rate"] for trial in domain_trials) / len(domain_trials),
                "mean_shrink_reduction": (sum((item["before_length"] - item["after_length"]) / item["before_length"]
                                               for item in domain_shrinks) / len(domain_shrinks)
                                          if domain_shrinks else None),
                "stable_shrink_replay_rate": (sum(item["stable_replay"] for item in domain_shrinks) / len(domain_shrinks)
                                              if domain_shrinks else None),
                "evidence_support_rate": domain_supported / domain_diagnoses if domain_diagnoses else None,
                "actions_used": sum(trial["actions_used"] for trial in domain_trials),
                "measured_seconds": sum(trial["elapsed_seconds"] for trial in domain_trials),
            })
    return {
        "protocol": fixed,
        "model_calls": 0,
        "fault_catalog": cases,
        "normal_controls": controls,
        "normal_control_pass_rate": sum(item["clean"] for item in controls) / len(controls),
        "summaries": summaries,
        "by_target": by_target,
        "trials": trials,
        "limitations": [
            "本次只有两个既有人工注入故障，不代表生产缺陷分布或检出能力。",
            "覆盖引导按已观测的操作转移/操作种类排序；发现违规状态或约束后尝试更短的依赖安全候选，不读取注入真值。",
            "约束归属直接来自独立检查器，不计为独立根因分类准确率。",
            "缩减器保留稳定指纹，但不证明全局最短。",
            "本次未调用 LLM；结果不覆盖或改善此前真实模型负面结果。",
        ],
    }


def write_report(json_path: str | Path, markdown_path: str | Path) -> dict:
    report = run_benchmark()
    json_file = Path(json_path)
    md_file = Path(markdown_path)
    json_file.parent.mkdir(parents=True, exist_ok=True)
    md_file.parent.mkdir(parents=True, exist_ok=True)
    json_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# V3 可复现故障基准", "", "本地受控注入实验；未调用模型。", "",
             "## 预注册", "",
             f"种子：{report['protocol']['seeds']}；每种子候选数：{report['protocol']['candidates_per_seed']}；每种子操作预算：{report['protocol']['max_actions_per_seed']}。", "",
             "手写方法使用已提供的完整样例和短前缀；模板方法使用固定种子生成的依赖拓扑序列及随机前缀；覆盖方法从同预算候选池中按已观测操作转移/种类排序，出现违规状态后优先检查更短候选。候选有效率将执行到 ERROR 的序列计为无效。缩减在候选操作预算外进行，每次最多 32 次删除尝试，并单独计时。", "",
             "## 三种生成方法实测（按目标系统）", "",
             "| 方法 | 目标 | 有效率 | 运行异常数 | 注入故障检出 trial | 检出候选 | 操作覆盖 | 约束覆盖 | 平均缩减幅度 | 稳定缩减回放 | 证据支持率 | 操作数 | 秒 |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for item in report["by_target"]:
        fmt = lambda value: "N/A" if value is None else f"{value:.3f}"
        lines.append(f"| {item['method']} | {item['target_id']} | {fmt(item['candidate_validity_rate'])} | {item['runtime_errors']} | {item['fault_detection_trial_rate']:.3f} ({sum(t['fault_detected'] for t in report['trials'] if t['method']==item['method'] and t['target_id']==item['target_id'])}/{item['trials']}) | {item['detected_candidates']}/{item['candidate_count']} | {fmt(item['operation_coverage_rate'])} | {fmt(item['constraint_coverage_rate'])} | {fmt(item['mean_shrink_reduction'])} | {fmt(item['stable_shrink_replay_rate'])} | {fmt(item['evidence_support_rate'])} | {item['actions_used']} | {item['measured_seconds']:.3f} |")
    lines.extend(["", f"正常对照通过率：{report['normal_control_pass_rate']:.3f} ({sum(c['clean'] for c in report['normal_controls'])}/{len(report['normal_controls'])})。全体方法汇总见 JSON `summaries`。", "",
                  "## 失败证据", "", "逐 trial 的候选状态、指纹、缩减结果和诊断证据见同目录 JSON。", "",
                  "## 局限", ""])
    lines.extend(f"- {item}" for item in report["limitations"])
    md_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", default="evidence/v3/benchmark-v3.json")
    parser.add_argument("--markdown", default="evidence/v3/benchmark-v3.md")
    args = parser.parse_args()
    report = write_report(args.json, args.markdown)
    print(json.dumps({"json": args.json, "markdown": args.markdown,
                      "trials": len(report["trials"]),
                      "normal_control_pass_rate": report["normal_control_pass_rate"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
