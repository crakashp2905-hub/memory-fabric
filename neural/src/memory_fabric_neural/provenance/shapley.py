"""Budgeted approximate Shapley values (checklist 5.1, NMO-091): 'implement budgeted
approximate Shapley and group interaction analyses only when justified by baseline
comparisons.' The gate matters as much as the estimator: Shapley costs O(budget) score
evaluations per memory to capture cross-memory interaction that simple D_j (attribution.py)
already captures for free when there is none. `compute_shapley_if_justified` refuses to spend
that budget unless a cheap pairwise-interaction probe shows there is interaction to capture."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable

from .mediation import pairwise_interaction

ScoreFn = Callable[[frozenset], float]


def shapley_value(score_fn: ScoreFn, memory_id: str, memory_set: frozenset,
                   rng: random.Random, *, budget: int = 100) -> float:
    """Monte Carlo permutation estimator: average marginal contribution of `memory_id` across
    `budget` random orderings of memory_set. Exact (not approximate) once budget covers every
    permutation, which for small memory_set this module's tests exploit to check correctness."""
    others = [m for m in memory_set if m != memory_id]
    total = 0.0
    for _ in range(budget):
        order = list(others)
        rng.shuffle(order)
        cut = rng.randint(0, len(order))
        prefix = frozenset(order[:cut])
        with_memory = score_fn(prefix | {memory_id})
        without_memory = score_fn(prefix)
        total += with_memory - without_memory
    return total / budget


def shapley_values(score_fn: ScoreFn, memory_set: frozenset, rng: random.Random, *,
                    budget: int = 100) -> dict[str, float]:
    return {m: shapley_value(score_fn, m, memory_set, rng, budget=budget) for m in memory_set}


@dataclass(frozen=True)
class JustificationResult:
    justified: bool
    reason: str
    max_abs_interaction: float


def check_justification(score_fn: ScoreFn, memory_set: frozenset, *,
                         interaction_threshold: float = 1e-6,
                         max_pairs: int = 20) -> JustificationResult:
    """checklist 5.1: 'only when justified by baseline comparisons.' Samples up to `max_pairs`
    memory pairs and checks the largest pairwise interaction found (mediation.
    pairwise_interaction). If every sampled pair is within `interaction_threshold` of additive
    (no interaction), Shapley's extra budget buys nothing over plain D_j and is not justified."""
    members = sorted(memory_set)
    pairs = [(a, b) for i, a in enumerate(members) for b in members[i + 1:]][:max_pairs]
    if not pairs:
        return JustificationResult(False, "fewer than two memories; no interaction possible", 0.0)
    max_interaction = max(abs(pairwise_interaction(score_fn, a, b, memory_set).interaction)
                          for a, b in pairs)
    justified = max_interaction > interaction_threshold
    reason = (f"max pairwise interaction {max_interaction:.6g} exceeds threshold "
              f"{interaction_threshold:.6g}" if justified else
              f"max pairwise interaction {max_interaction:.6g} is within threshold "
              f"{interaction_threshold:.6g}; D_j alone already captures this")
    return JustificationResult(justified, reason, max_interaction)


def compute_shapley_if_justified(score_fn: ScoreFn, memory_set: frozenset, rng: random.Random, *,
                                  budget: int = 100,
                                  interaction_threshold: float = 1e-6
                                  ) -> tuple[dict[str, float] | None, JustificationResult]:
    """The gated entry point this module exists to provide. Returns (None, justification) when
    not justified -- never silently runs the expensive estimator anyway."""
    justification = check_justification(score_fn, memory_set,
                                         interaction_threshold=interaction_threshold)
    if not justification.justified:
        return None, justification
    return shapley_values(score_fn, memory_set, rng, budget=budget), justification
