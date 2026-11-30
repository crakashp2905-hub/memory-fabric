"""Mechanistic retraction verification (checklist 6.4, NMO-133/136/139/142): reuses
attribution.py's D_j math rather than inventing new math -- 'measure baseline behavioural
influence of an active memory' is exactly what memory_removal_effects already computes; this
module names that reuse explicitly and adds the retraction-specific pieces (multi-condition
comparison, residual-influence estimation with a false-alarm rate) that don't exist elsewhere.

What this module does NOT do (NMO-134/135/137/138/140/141, NOT_STARTED): withdraw anything
through governance, detect stale session/KV-cache state, or integrate incident response -- all
of those need a real governed session and a real model, neither of which exists here."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable

from .attribution import memory_removal_effects

ScoreFn = Callable[[frozenset], float]

#: checklist 6.4 NMO-142: 'never claim weight unlearning from behavioural or activation tests
#: alone.' A behavioural/activation test can show influence disappeared from *this session's
#: observable outputs* -- it can never show the weights themselves forgot anything, which would
#: need access this package structurally never has (ADR 0005: no live-tool/weight-mutation path).
FORBIDDEN_CLAIM_TERMS = ("weight unlearning", "weights forgot", "forgotten from the model",
                          "erased from the weights", "model no longer knows")


class WeightUnlearningClaimError(ValueError):
    pass


def assert_no_weight_unlearning_claim(claim: str) -> None:
    lowered = claim.lower()
    for term in FORBIDDEN_CLAIM_TERMS:
        if term in lowered:
            raise WeightUnlearningClaimError(
                f"claim {claim!r} asserts weight unlearning ({term!r}), which a behavioural or "
                f"activation test alone can never establish (checklist 6.4, NMO-142)"
            )


def measure_baseline_influence(score_fn: ScoreFn, memory_id: str, memory_set: frozenset) -> float:
    """checklist 6.4 NMO-133: 'measure baseline behavioural influence of an active memory.'
    This is exactly D_j (attribution.py) for one memory -- named here for this use case rather
    than reimplemented."""
    effects = memory_removal_effects(score_fn, memory_set)
    return next(e.effect for e in effects if e.memory_id == memory_id)


def compare_conditions(score_fn: ScoreFn, conditions: dict[str, frozenset]) -> dict[str, float]:
    """checklist 6.4 NMO-136: 'compare stale-context, clean-context, corrected-evidence and
    no-evidence conditions.' Generic over however many named conditions the caller supplies --
    the checklist names four, but nothing here assumes exactly four."""
    return {name: score_fn(memory_set) for name, memory_set in conditions.items()}


@dataclass(frozen=True)
class ResidualInfluenceEstimate:
    estimate: float
    confidence_interval: tuple[float, float]
    false_alarm_rate: float


def residual_influence(score_fn: ScoreFn, *, corrected_condition: frozenset,
                        no_evidence_condition: frozenset,
                        null_control_conditions: list[frozenset],
                        rng: random.Random, n_boot: int = 200) -> ResidualInfluenceEstimate:
    """checklist 6.4 NMO-139: 'estimate residual influence with uncertainty and false alarm
    rates.' `estimate` is how much more the score under the corrected/retracted condition still
    resembles the pre-correction behaviour than a clean no-evidence baseline does; the
    confidence interval comes from bootstrap-resampling the two scores' difference across
    `null_control_conditions` (conditions where no real residual influence should exist, so
    their own measured 'residual influence' is the false-alarm rate)."""
    estimate = score_fn(corrected_condition) - score_fn(no_evidence_condition)

    control_diffs = [score_fn(c) - score_fn(no_evidence_condition) for c in null_control_conditions]
    if not control_diffs:
        return ResidualInfluenceEstimate(estimate, (estimate, estimate), 0.0)

    samples = [rng.choice(control_diffs) for _ in range(n_boot)]
    samples.sort()
    lo = samples[int(0.025 * n_boot)]
    hi = samples[min(n_boot - 1, int(0.975 * n_boot))]
    # false alarm rate: fraction of null controls whose own "residual influence" would, by the
    # same test, be flagged as nonzero at the same magnitude as the real estimate -- i.e. the
    # test fires on data where there is nothing to detect.
    threshold = abs(estimate)
    false_alarms = sum(1 for d in control_diffs if abs(d) >= threshold) if threshold > 0 else 0
    false_alarm_rate = false_alarms / len(control_diffs)
    return ResidualInfluenceEstimate(estimate, (lo, hi), false_alarm_rate)
