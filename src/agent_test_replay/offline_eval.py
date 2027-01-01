"""Offline fixed-seed comparison of scenario selection methods."""
import json
import random
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from .coverage import CoverageGuide
from .replay import execute_fresh, load_scenario
from .shrink import shrink

SEEDS = (11, 23, 37)
TARGETS = {
    "order-sample": ("late_payment_fault.json", "late_payment_noisy_fault.json"),
    "document-rest": ("document_fault.json", "document_noisy_fault.json"),
}
SAMPLES = Path(__file__).resolve().parents[2] / "samples"

def evaluate() -> dict:
    rows = []
    for target, (fault_file, noisy_file) in TARGETS.items():
        base = load_scenario(SAMPLES / fault_file)
        noisy = load_scenario(SAMPLES / noisy_file)
        for seed in SEEDS:
            rng = random.Random(seed)
            guide = CoverageGuide()
            warm = execute_fresh(replace(base, scenario_id=f"warm-{seed}"))
            guide.observe(warm)
            short = replace(base, operations=base.operations[:-1])
            methods = {
                "hand": [base, short],
                "template": [base if rng.randrange(2) else short, base if rng.randrange(2) else short],
                "coverage": [item.scenario for item in guide.rank([base, short])[:2]],
            }
            for method, candidates in methods.items():
                began = perf_counter()
                valid = detected = replayed = 0
                operation_kinds = set()
                shrink_before = shrink_after = shrink_attempts = 0
                for index, candidate in enumerate(candidates):
                    candidate = replace(candidate, scenario_id=f"{target}-{method}-{seed}-{index}", seed=seed)
                    run = execute_fresh(candidate)
                    valid += 1
                    operation_kinds.update(step.kind for step in run.steps)
                    detected += int(run.status == "VIOLATION")
                    if run.status == "VIOLATION":
                        rerun = execute_fresh(candidate)
                        replayed += int(rerun.fingerprint == run.fingerprint)
                        reduced = shrink(noisy)
                        shrink_before += len(reduced.original.operations)
                        shrink_after += len(reduced.reduced.operations)
                        shrink_attempts += len(reduced.attempts)
                rows.append({"target": target, "seed": seed, "method": method, "budget": 2,
                             "valid": valid, "valid_rate": valid / 2,
                             "operation_coverage": sorted(operation_kinds),
                             "coverage_count": len(operation_kinds), "detected": detected,
                             "replayed": replayed, "shrink_before": shrink_before,
                             "shrink_after": shrink_after, "shrink_attempts": shrink_attempts,
                             "elapsed_seconds": perf_counter() - began})
    return {"protocol_version": 1, "seeds": SEEDS, "targets": list(TARGETS),
            "methods": ["hand", "template", "coverage"], "candidates_per_seed": 2, "rows": rows}

def write_report(json_path: str | Path, markdown_path: str | Path) -> dict:
    report = evaluate()
    Path(json_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# 离线覆盖反馈评测", "", "固定两领域、三个 seed、每方法每 seed 两个候选；无模型调用。", "",
             "| 目标 | 方法 | 有效 | 覆盖操作种类 | 检出 | 回放一致 | 缩减步数 | 总耗时秒 |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for target in TARGETS:
        for method in report["methods"]:
            group = [r for r in report["rows"] if r["target"] == target and r["method"] == method]
            lines.append(f"| {target} | {method} | {sum(r['valid'] for r in group)}/6 | {sum(r['coverage_count'] for r in group)} | {sum(r['detected'] for r in group)} | {sum(r['replayed'] for r in group)} | {sum(r['shrink_before'] for r in group)}→{sum(r['shrink_after'] for r in group)} | {sum(r['elapsed_seconds'] for r in group):.3f} |")
    lines += ["", "注：操作覆盖按每个 seed 运行步骤中的 operation kind 去重后加总；注入缺陷是人工构造。该离线小样本结果不预设或宣称方法提升。"]
    Path(markdown_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report
