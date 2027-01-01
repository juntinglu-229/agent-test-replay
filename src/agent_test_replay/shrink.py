"""Replay-backed failure reduction with a bounded attempt log."""

from dataclasses import asdict, dataclass, replace
from time import perf_counter

from .core import Operation, Scenario
from .replay import execute_fresh


@dataclass(frozen=True)
class Attempt:
    removed: tuple[str, ...]
    decision: str
    fingerprint: tuple[str, ...] = ()


@dataclass(frozen=True)
class ShrinkResult:
    original: Scenario
    reduced: Scenario
    fingerprint: tuple[str, ...]
    attempts: tuple[Attempt, ...]
    elapsed_seconds: float
    exhausted: bool


def shrink(scenario: Scenario, max_attempts: int = 100) -> ShrinkResult:
    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")
    start = perf_counter()
    baseline = execute_fresh(scenario)
    if baseline.status != "VIOLATION" or not baseline.fingerprint:
        raise ValueError("scenario must have a reproducible constraint violation")
    target = baseline.fingerprint
    current = list(scenario.operations)
    decisions: list[Attempt] = []

    def references(value) -> set[str]:
        found: set[str] = set()
        if isinstance(value, dict):
            source = value.get("$from")
            if isinstance(source, dict) and isinstance(source.get("operation_id"), str):
                found.add(source["operation_id"])
            for key, nested in value.items():
                if key.endswith("_ref") and isinstance(nested, str):
                    found.add(nested)
                found.update(references(nested))
        elif isinstance(value, list):
            for nested in value:
                found.update(references(nested))
        return found

    def dependencies_valid(candidate: list[Operation]) -> bool:
        kept = {op.operation_id for op in candidate}
        for op in candidate:
            declared = op.payload.get("depends_on", [])
            if not isinstance(declared, list):
                return False
            required = set(declared) | references(op.payload)
            if not required <= kept:
                return False
        return True

    def try_remove(block: list[Operation]) -> bool:
        nonlocal current
        removed = {op.operation_id for op in block}
        candidate = [op for op in current if op.operation_id not in removed]
        if not dependencies_valid(candidate):
            decisions.append(Attempt(tuple(op.operation_id for op in block), "INVALID_DEPENDENCY"))
            return False
        try:
            run = execute_fresh(replace(scenario, operations=tuple(candidate)))
        except ValueError:
            decisions.append(Attempt(tuple(op.operation_id for op in block), "INVALID_DEPENDENCY"))
            return False
        if run.status == "VIOLATION" and run.fingerprint == target:
            decisions.append(Attempt(tuple(op.operation_id for op in block), "KEEP_REMOVAL", run.fingerprint))
            current = candidate
            return True
        decisions.append(Attempt(tuple(op.operation_id for op in block), "RESTORE", run.fingerprint))
        return False

    block_size = max(2, len(current) // 2)
    while block_size >= 2 and len(decisions) < max_attempts:
        changed = False
        for offset in range(0, len(current), block_size):
            if len(decisions) >= max_attempts:
                break
            if try_remove(current[offset:offset + block_size]):
                changed = True
                break
        if not changed:
            block_size = max(2, block_size // 2) if block_size > 2 else 1
        else:
            block_size = min(block_size, max(2, len(current) // 2))

    changed = True
    while changed and len(decisions) < max_attempts:
        changed = False
        for op in list(current):
            if len(decisions) >= max_attempts:
                break
            if try_remove([op]):
                changed = True
                break

    return ShrinkResult(scenario, replace(scenario, operations=tuple(current)), target,
                        tuple(decisions), perf_counter() - start, len(decisions) >= max_attempts)


def shrink_json(result: ShrinkResult) -> dict:
    value = asdict(result)
    value["original_length"] = len(result.original.operations)
    value["reduced_length"] = len(result.reduced.operations)
    value["attempt_count"] = len(result.attempts)
    return value
