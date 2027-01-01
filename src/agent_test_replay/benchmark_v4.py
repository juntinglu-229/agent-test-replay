"""V4 legal-transition candidate generation and controlled comparison."""

import argparse
from collections import Counter
import json
import random
from dataclasses import dataclass, replace
from pathlib import Path
from time import perf_counter

from .core import Operation, Scenario
from .coverage import CoverageGuide
from .replay import execute_fresh, load_scenario
from .shrink import shrink


@dataclass(frozen=True)
class CandidateProposal:
    scenario: Scenario
    rules: tuple[str, ...]
    precedence_edges: tuple[tuple[str, str, str], ...]


def _direct_reference_edges(operations: tuple[Operation, ...]) -> list[tuple[str, str, str]]:
    ids = {operation.operation_id for operation in operations}
    edges = []
    for operation in operations:
        for key, value in operation.payload.items():
            if key.endswith("_ref") and isinstance(value, str) and value in ids:
                edges.append((value, operation.operation_id, f"reference:{key}"))
    return edges


def _order_transition_edges(operations: tuple[Operation, ...]) -> list[tuple[str, str, str]]:
    by_id = {operation.operation_id: operation for operation in operations}
    starts = [operation for operation in operations if operation.kind == "start_payment"]
    cancels = [operation for operation in operations if operation.kind == "cancel_order"]
    callbacks = [operation for operation in operations
                 if operation.kind == "payment_callback" and operation.payload.get("succeeded") is True]
    edges = []
    for start in starts:
        order_ref = start.payload.get("order_ref")
        for cancel in cancels:
            if cancel.payload.get("order_ref") == order_ref:
                edges.append((start.operation_id, cancel.operation_id,
                              "order.pending-payment-required-for-cancel"))
        for callback in callbacks:
            attempt = by_id.get(callback.payload.get("attempt_ref"))
            if attempt is not None and attempt.payload.get("order_ref") == order_ref:
                for cancel in cancels:
                    if cancel.payload.get("order_ref") == order_ref:
                        edges.append((cancel.operation_id, callback.operation_id,
                                      "order.success-callback-after-cancel-is-legal"))
    return edges


def _document_transition_edges(operations: tuple[Operation, ...]) -> list[tuple[str, str, str]]:
    deletes = [operation for operation in operations if operation.kind == "delete_document"]
    edges = []
    for delete in deletes:
        document_ref = delete.payload.get("document_ref")
        for operation in operations:
            if operation.operation_id == delete.operation_id:
                continue
            if operation.payload.get("document_ref") != document_ref:
                continue
            if operation.kind == "update_document":
                edges.append((operation.operation_id, delete.operation_id,
                              "document.mutation-requires-active-resource"))
            elif operation.kind == "read_document" and operation.payload.get("expected_status") == 200:
                edges.append((operation.operation_id, delete.operation_id,
                              "document-200-read-requires-active-resource"))
            elif operation.kind == "read_document" and operation.payload.get("expected_status") == 404:
                edges.append((delete.operation_id, operation.operation_id,
                              "document-404-read-follows-delete"))
    return edges


def _precedence_edges(scenario: Scenario) -> list[tuple[str, str, str]]:
    edges = _direct_reference_edges(scenario.operations)
    if scenario.target_id == "order-sample":
        edges.extend(_order_transition_edges(scenario.operations))
    elif scenario.target_id == "document-rest":
        edges.extend(_document_transition_edges(scenario.operations))
    else:
        raise ValueError("no legal-transition profile is registered for target")
    return sorted(set(edges))


def generate_constrained_candidates(scenario: Scenario, seed: int,
                                    count: int = 5) -> list[CandidateProposal]:
    """Generate seeded topological candidates that satisfy references and state rules."""
    if seed < 0 or count < 1:
        raise ValueError("seed must be nonnegative and count positive")
    edges = _precedence_edges(scenario)
    predecessors = {operation.operation_id: set() for operation in scenario.operations}
    for before, after, _ in edges:
        predecessors[after].add(before)
    proposals = []
    for index in range(count):
        rng = random.Random(seed * 1009 + index * 9176 + 53)
        pending = list(scenario.operations)
        ordered = []
        placed: set[str] = set()
        while pending:
            ready = [operation for operation in pending
                     if predecessors[operation.operation_id] <= placed]
            if not ready:
                raise ValueError("legal-transition graph contains a cycle or missing operation")
            choice = rng.choice(ready)
            ordered.append(choice)
            pending.remove(choice)
            placed.add(choice.operation_id)
        length = rng.randint(1, len(ordered)) if ordered else 0
        candidate = replace(scenario,
                            scenario_id=f"{scenario.scenario_id}-v4-{seed}-{index}",
                            operations=tuple(ordered[:length]))
        proposals.append(CandidateProposal(candidate,
                                           tuple(sorted({edge[2] for edge in edges})),
                                           tuple(edges)))
    return proposals


def protocol() -> dict:
    return {
        "version": 1,
        "seeds": [101, 202, 303],
        "methods": ["hand", "template", "coverage", "constrained"],
        "candidates_per_seed": 5,
        "max_actions_per_candidate": 10,
        "max_actions_per_seed": 50,
        "shrink_attempt_limit_per_detected_trial": 32,
    }


def _registered_signature(fault_id: str) -> str:
    """Scoring-only labels, never passed into candidate generation or selection."""
    signatures = {
        "order-missing-reconciliation": "MISSING_RECONCILIATION|create_order|payment_callback",
        "document-stale-write-accepted": "STALE_WRITE_ACCEPTED|create_document|update_document",
    }
    try:
        return signatures[fault_id]
    except KeyError as exc:
        raise ValueError("fault has no registered scoring signature") from exc


def _canonical_fingerprints(fingerprints: list[str], steps: list[dict]) -> list[str]:
    kinds = {step["operation_id"]: step["kind"] for step in steps}
    normalized = []
    for fingerprint in fingerprints:
        parts = fingerprint.split("|")
        if len(parts) != 3:
            continue
        creator_kind = kinds.get(parts[1])
        trigger_kind = kinds.get(parts[2])
        if creator_kind and trigger_kind:
            normalized.append(f"{parts[0]}|{creator_kind}|{trigger_kind}")
    return sorted(set(normalized))


def _legacy_proposals(case: dict, method: str, source: Scenario, seed: int):
    from .benchmark_v3 import _candidate_lengths, generate_candidates

    if method == "hand":
        lengths = _candidate_lengths("hand", len(source.operations), seed)
        return [replace(source, operations=source.operations[:length]) for length in lengths]
    return generate_candidates(source, seed)


def _trial(case: dict, method: str, seed: int) -> dict:
    started = perf_counter()
    source = load_scenario(case["fault_sample"])
    source = replace(source, seed=seed, scenario_id=f"v4-{case['fault_id']}-{seed}")
    generation_view = replace(source, adapter_version="1", faults={})
    guide = CoverageGuide()
    observed_states: set[tuple] = set()
    seen_transitions: set[tuple] = set()
    if method == "constrained":
        proposals = generate_constrained_candidates(generation_view, seed,
                                                    protocol()["candidates_per_seed"])
        scenarios = [replace(proposal.scenario, adapter_version=source.adapter_version,
                             faults=source.faults) for proposal in proposals]
        rules = [proposal.rules for proposal in proposals]
        edges = [proposal.precedence_edges for proposal in proposals]
    else:
        scenarios = [replace(proposal, adapter_version=source.adapter_version,
                             faults=source.faults)
                     for proposal in _legacy_proposals(case, method, generation_view, seed)]
        rules = [()] * len(scenarios)
        edges = [()] * len(scenarios)
    remaining = set(range(len(scenarios)))
    candidates = []
    detected = []
    action_count = 0
    covered_kinds: set[str] = set()
    observed_violations: set[str] = set()
    for index in range(protocol()["candidates_per_seed"]):
        if method == "coverage":
            from .benchmark_v3 import _next_coverage_candidate
            proposal_index, selection_reason = _next_coverage_candidate(
                scenarios, guide, observed_states, seen_transitions, remaining)
        else:
            proposal_index = index
            selection_reason = ("legal transition graph" if method == "constrained"
                                else "fixed handwritten case" if method == "hand" and index == 0
                                else f"legacy {method}")
        proposed = scenarios[proposal_index]
        scenario = replace(proposed, scenario_id=f"v4-{case['fault_id']}-{method}-{seed}-{index}")
        length = len(scenario.operations)
        if length > 10 or action_count + length > 50:
            candidates.append({"index": index, "valid": False, "reason": "action budget exceeded"})
            continue
        action_count += length
        try:
            run = execute_fresh(scenario)
        except (TypeError, ValueError) as exc:
            candidates.append({"index": index, "valid": False,
                               "reason": f"{type(exc).__name__}: {exc}"})
            continue
        steps = [{"operation_id": step.operation_id, "kind": step.kind,
                  "outcome": step.outcome, "error": step.error} for step in run.steps]
        canonical = _canonical_fingerprints(list(run.fingerprint), steps)
        match = _registered_signature(case["fault_id"]) in canonical
        valid = run.status != "ERROR"
        candidate = {
            "index": index,
            "operation_count": length,
            "operation_ids": [operation.operation_id for operation in scenario.operations],
            "valid": valid,
            "status": run.status,
            "execution_errors": [step.error for step in run.steps if step.error],
            "violations": list(run.violations),
            "raw_fingerprints": list(run.fingerprint),
            "canonical_fingerprints": canonical,
            "registered_fault_match": match,
            "steps": steps,
            "event_ids": [event.event_id for event in run.events],
            "selection_reason": selection_reason,
            "transition_rules": list(rules[proposal_index]),
            "precedence_edges": [list(edge) for edge in edges[proposal_index]],
        }
        candidates.append(candidate)
        covered_kinds.update(step.kind for step in run.steps)
        observed_violations.update(value.split(":", 1)[0] for value in run.violations)
        guide.observe(run)
        observed_states.add((run.status, tuple(sorted(run.final_state)),
                             tuple(sorted({step.outcome for step in run.steps}))))
        step_kinds = [step.kind for step in run.steps]
        seen_transitions.update((run.target_id, pair) for pair in zip(step_kinds, step_kinds[1:]))
        if match:
            detected.append((scenario, run, canonical))

    reduction = None
    diagnosis = {"items": [], "supported_count": 0, "unknown_count": 0}
    if detected:
        scenario, run, _ = detected[0]
        reduced = shrink(scenario, max_attempts=protocol()["shrink_attempt_limit_per_detected_trial"])
        replayed = execute_fresh(reduced.reduced)
        replay_steps = [{"operation_id": step.operation_id, "kind": step.kind,
                         "outcome": step.outcome, "error": step.error} for step in replayed.steps]
        replay_canonical = _canonical_fingerprints(list(replayed.fingerprint), replay_steps)
        reduction = {
            "before_length": len(reduced.original.operations),
            "after_length": len(reduced.reduced.operations),
            "removed_operation_ids": [operation.operation_id for operation in reduced.original.operations
                                      if operation.operation_id not in {op.operation_id for op in reduced.reduced.operations}],
            "retained_operation_ids": [operation.operation_id for operation in reduced.reduced.operations],
            "attempt_count": len(reduced.attempts),
            "elapsed_seconds": reduced.elapsed_seconds,
            "stable_replay": replayed.status == "VIOLATION" and replayed.fingerprint == reduced.fingerprint,
            "registered_fault_match": _registered_signature(case["fault_id"]) in replay_canonical,
            "raw_fingerprint": list(reduced.fingerprint),
            "canonical_fingerprints": replay_canonical,
        }
        from .benchmark_v3 import audit_failure
        diagnosis = audit_failure(run, reduced.reduced)

    return {
        "fault_id": case["fault_id"],
        "target_id": case["target_id"],
        "method": method,
        "seed": seed,
        "candidate_budget": protocol()["candidates_per_seed"],
        "action_budget": protocol()["max_actions_per_seed"],
        "actions_used": action_count,
        "valid_count": sum(bool(candidate.get("valid")) for candidate in candidates),
        "runtime_error_count": sum(candidate.get("status") == "ERROR" for candidate in candidates),
        "fault_detected": bool(detected),
        "detected_candidate_count": sum(candidate.get("registered_fault_match", False)
                                         for candidate in candidates),
        "operation_coverage_rate": len(covered_kinds) / len({op.kind for op in source.operations}),
        "constraint_coverage_rate": 1.0 if observed_violations else 0.0,
        "observed_constraint_kinds": sorted(observed_violations),
        "reduction": reduction,
        "diagnosis": diagnosis,
        "candidates": candidates,
        "elapsed_seconds": perf_counter() - started,
    }


def _summarize(trials: list[dict], method: str, cases: list[dict]) -> list[dict]:
    rows = []
    for case in cases:
        selected = [trial for trial in trials if trial["method"] == method
                    and trial["fault_id"] == case["fault_id"]]
        count = sum(trial["candidate_budget"] for trial in selected)
        valid = sum(trial["valid_count"] for trial in selected)
        reductions = [trial["reduction"] for trial in selected if trial["reduction"]]
        diagnoses = [item for trial in selected for item in trial["diagnosis"]["items"]]
        rows.append({
            "method": method,
            "fault_id": case["fault_id"],
            "target_id": case["target_id"],
            "trials": len(selected),
            "candidate_count": count,
            "candidate_validity_rate": valid / count if count else None,
            "runtime_errors": sum(trial["runtime_error_count"] for trial in selected),
            "fault_detection_trial_rate": sum(trial["fault_detected"] for trial in selected) / len(selected),
            "detected_candidates": sum(trial["detected_candidate_count"] for trial in selected),
            "operation_coverage_rate": sum(trial["operation_coverage_rate"] for trial in selected) / len(selected),
            "constraint_coverage_rate": sum(trial["constraint_coverage_rate"] for trial in selected) / len(selected),
            "stable_replay_rate": (sum(item["stable_replay"] for item in reductions) / len(reductions)
                                   if reductions else None),
            "mean_reduction_ratio": (sum((item["before_length"] - item["after_length"])
                                          / item["before_length"] for item in reductions) / len(reductions)
                                     if reductions else None),
            "evidence_support_rate": (sum(item["diagnosis"] != "UNKNOWN" for item in diagnoses) / len(diagnoses)
                                      if diagnoses else None),
            "actions_used": sum(trial["actions_used"] for trial in selected),
            "measured_seconds": sum(trial["elapsed_seconds"] for trial in selected),
        })
    return rows


def run_benchmark() -> dict:
    from .benchmark_v3 import _normal_controls, fault_catalog

    fixed = protocol()
    cases = fault_catalog()
    trials = [_trial(case, method, seed)
              for case in cases for method in fixed["methods"] for seed in fixed["seeds"]]
    by_target = [row for method in fixed["methods"] for row in _summarize(trials, method, cases)]
    controls = _normal_controls(cases, fixed["seeds"])
    v3_order_errors = Counter(
        error
        for trial in trials
        if trial["target_id"] == "order-sample" and trial["method"] in ("template", "coverage")
        for candidate in trial["candidates"]
        for error in candidate.get("execution_errors", [])
    )
    return {
        "protocol": fixed,
        "model_calls": 0,
        "method_definitions": {
            "hand": "V3 fixed full sample plus four single-operation prefixes",
            "template": "V3 seeded topological permutation and random legal prefix",
            "coverage": "V3 novelty/state-feedback selector over its seeded candidate pool",
            "constrained": "seeded topological generation with explicit reference and adapter state-transition constraints",
        },
        "v3_order_runtime_error_analysis": {
            "counts_from_legacy_template_and_coverage_trials": dict(sorted(v3_order_errors.items())),
            "interpretation": [
                "start_payment was scheduled after cancel_order, but payment start requires a pending order",
                "successful payment_callback was scheduled before cancel_order, making the subsequent cancellation invalid because the order was already paid",
            ],
            "added_order_rules": [
                "order.pending-payment-required-for-cancel: start_payment precedes same-order cancel_order",
                "order.success-callback-after-cancel-is-legal: same-order cancel_order precedes successful payment_callback when both exist",
            ],
        },
        "generation_isolation": {
            "fault_flags_removed_before_candidate_generation": True,
            "fault_adapter_configuration_attached_after_generation_for_execution": True,
            "scoring_signatures_passed_to_generator": False,
        },
        "fault_scoring": {
            "order-missing-reconciliation": "MISSING_RECONCILIATION|create_order|payment_callback",
            "document-stale-write-accepted": "STALE_WRITE_ACCEPTED|create_document|update_document",
            "normalization": "raw operation IDs are normalized to creator/trigger operation kinds after execution",
            "candidate_generator_access": False,
        },
        "normal_controls": controls,
        "normal_control_pass_rate": sum(item["clean"] for item in controls) / len(controls),
        "summaries": by_target,
        "trials": trials,
        "limitations": [
            "受约束方法依赖适配器显式状态规则；尚未证明这些规则能迁移到未见系统。",
            "本次只评测两个既有人工注入故障和本地目标。",
            "规范化评分忽略具体操作 ID，但仍匹配登记的约束种类和触发操作种类。",
            "缩减回放有尝试上限，不证明全局最短。",
            "本次没有调用 LLM 或外部服务；此前真实模型负面结果保持不变。",
        ],
    }


def write_report(json_path: str | Path, markdown_path: str | Path) -> dict:
    report = run_benchmark()
    json_file = Path(json_path)
    markdown_file = Path(markdown_path)
    json_file.parent.mkdir(parents=True, exist_ok=True)
    markdown_file.parent.mkdir(parents=True, exist_ok=True)
    json_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# V4 合法转移候选基准", "",
        "本地受控实验；不调用模型。四种方法使用相同种子和候选/操作预算，候选生成器不接收故障评分签名。", "",
        f"预注册：种子 {report['protocol']['seeds']}；每种子每种方法 {report['protocol']['candidates_per_seed']} 个候选；操作预算 {report['protocol']['max_actions_per_seed']}；缩减最多 {report['protocol']['shrink_attempt_limit_per_detected_trial']} 次删除尝试。", "",
        "## V3 订单异常分析", "",
        "V3 的运行异常计数和新增转移规则见 JSON `v3_order_runtime_error_analysis`。异常分别来自在取消后发起支付，或支付成功后再取消；V4 仅按订单状态前置条件排序。候选生成收到清除 fault flags 的基础场景，注入配置在生成后附回执行对象。", "",
        "## 按领域结果", "",
        "| 方法 | 目标 | 有效率 | 运行异常 | 注入故障检出 trial | 检出候选 | 稳定缩减回放 | 平均缩减 | 证据支持率 | 操作数 | 秒 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in report["summaries"]:
        pct = lambda value: "N/A" if value is None else f"{value:.3f}"
        lines.append(
            f"| {row['method']} | {row['target_id']} | {pct(row['candidate_validity_rate'])} | {row['runtime_errors']} | {row['fault_detection_trial_rate']:.3f} ({sum(trial['fault_detected'] for trial in report['trials'] if trial['method']==row['method'] and trial['target_id']==row['target_id'])}/{row['trials']}) | {row['detected_candidates']}/{row['candidate_count']} | {pct(row['stable_replay_rate'])} | {pct(row['mean_reduction_ratio'])} | {pct(row['evidence_support_rate'])} | {row['actions_used']} | {row['measured_seconds']:.3f} |"
        )
    lines.extend([
        "", f"正常对照：{sum(item['clean'] for item in report['normal_controls'])}/{len(report['normal_controls'])} 通过。", "",
        "逐候选依赖、状态规则、执行异常、规范化指纹、缩减和证据引用见 JSON。", "",
        "## 局限", "",
    ])
    lines.extend(f"- {item}" for item in report["limitations"])
    markdown_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", default="evidence/v4/benchmark-v4.json")
    parser.add_argument("--markdown", default="evidence/v4/benchmark-v4.md")
    args = parser.parse_args()
    report = write_report(args.json, args.markdown)
    print(json.dumps({"json": args.json, "markdown": args.markdown,
                      "trials": len(report["trials"]),
                      "normal_control_pass_rate": report["normal_control_pass_rate"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
