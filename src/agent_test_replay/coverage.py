"""Deterministic coverage-guided candidate ranking; no model calls."""

from dataclasses import dataclass
from typing import Iterable

from .core import Run, Scenario
from .replay import execute_fresh


@dataclass(frozen=True)
class CandidateScore:
    scenario: Scenario
    run: Run
    new_operations: tuple[str, ...]
    new_constraints: tuple[str, ...]
    score: int


class CoverageGuide:
    def __init__(self) -> None:
        self.operations: set[tuple[str, str]] = set()
        self.constraints: set[tuple[str, str]] = set()
        self.fingerprints: set[tuple[str, tuple[str, ...]]] = set()

    def observe(self, run: Run) -> None:
        for step in run.steps:
            self.operations.add((run.target_id, step.kind))
        for violation in run.violations:
            self.constraints.add((run.target_id, violation.split(":", 1)[0]))
        if run.fingerprint:
            self.fingerprints.add((run.target_id, run.fingerprint))

    def rank(self, candidates: Iterable[Scenario]) -> list[CandidateScore]:
        scored = []
        for scenario in candidates:
            run = execute_fresh(scenario)
            ops = tuple(sorted({op.kind for op in scenario.operations
                                if (scenario.target_id, op.kind) not in self.operations}))
            constraints = tuple(sorted({v.split(":", 1)[0] for v in run.violations
                                        if (scenario.target_id, v.split(":", 1)[0]) not in self.constraints}))
            novel_failure = bool(run.fingerprint and (scenario.target_id, run.fingerprint) not in self.fingerprints)
            score = len(ops) * 10 + len(constraints) * 20 + int(novel_failure) * 5
            scored.append(CandidateScore(scenario, run, ops, constraints, score))
        return sorted(scored, key=lambda item: (-item.score, item.scenario.scenario_id))
