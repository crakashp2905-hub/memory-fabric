"""Attribution engine (checklist 5.1, P0): which memories a decision's score depends on, and
how confidently. This module is deliberately score-agnostic -- it takes a caller-supplied
scoring function S(memory_set) -> float (checklist's S(f(x,M))) and never evaluates a model
itself; the NeuralRuntime/ActivationRecorder modules in this package are one possible source of
S, and memory_fabric_labs's existing leave-one-out CDM baseline is another (wiring that
comparison up is integration/ work, not yet built -- see research/checklist/nmo-ledger.json).

Every output here is a MechanisticAttribution with authority='none' by construction (reuses
provenance.receipts' enforcement) and an explicit abstain flag -- checklist: 'implement
abstention when attribution is weak, ambiguous, incomplete or unstable.'
"""

from __future__ import annotations

import random
import statistics
from dataclasses import dataclass, field
from typing import Callable

from ..capture.schema import ExecutionTrace

ScoreFn = Callable[[frozenset], float]


#: checklist 3.3: "version execution, trace, component, intervention and analysis schemas" --
#: the versioned, serializable envelope for one attribution finding. None of RemovalEffect /
#: SubstitutionEffect / RankedCandidate / BaselineComparison below carry a schema_id of their
#: own; this wraps whichever one a caller persists or exports.
ANALYSIS_SCHEMA_ID = "memory-fabric-neural.analysis-record.v1"

ANALYSIS_KINDS = ("removal", "substitution", "ranked_candidate", "baseline_comparison")


@dataclass
class AnalysisRecord:
    kind: str
    payload: dict
    schema_id: str = ANALYSIS_SCHEMA_ID

    def __post_init__(self) -> None:
        if self.kind not in ANALYSIS_KINDS:
            raise ValueError(f"unknown analysis kind {self.kind!r}; known: {ANALYSIS_KINDS}")

    @classmethod
    def from_removal_effect(cls, e: "RemovalEffect") -> "AnalysisRecord":
        return cls(kind="removal", payload={"memory_id": e.memory_id,
                                             "score_with": e.score_with,
                                             "score_without": e.score_without,
                                             "effect": e.effect})

    @classmethod
    def from_substitution_effect(cls, e: "SubstitutionEffect") -> "AnalysisRecord":
        return cls(kind="substitution",
                    payload={"memory_id": e.memory_id, "substitute_id": e.substitute_id,
                             "score_with_original": e.score_with_original,
                             "score_with_substitute": e.score_with_substitute,
                             "effect": e.effect})

    @classmethod
    def from_ranked_candidate(cls, c: "RankedCandidate") -> "AnalysisRecord":
        return cls(kind="ranked_candidate",
                    payload={"memory_id": c.memory_id, "effect": c.effect,
                             "confidence_interval": list(c.confidence_interval),
                             "abstain": c.abstain, "abstain_reason": c.abstain_reason})

    @classmethod
    def from_baseline_comparison(cls, b: "BaselineComparison") -> "AnalysisRecord":
        return cls(kind="baseline_comparison",
                    payload={"candidate_effects": dict(b.candidate_effects),
                             "baseline_effects": dict(b.baseline_effects),
                             "agreement": b.agreement()})


@dataclass
class RemovalEffect:
    """D_j = S(f(x, M)) - S(f(x, M without m_j)) -- checklist 5.1's own notation."""

    memory_id: str
    score_with: float
    score_without: float

    @property
    def effect(self) -> float:
        return self.score_with - self.score_without


@dataclass
class RankedCandidate:
    memory_id: str
    effect: float
    confidence_interval: tuple[float, float]
    abstain: bool
    abstain_reason: str = ""


def memory_removal_effects(score_fn: ScoreFn, memory_set: frozenset) -> list[RemovalEffect]:
    """One D_j per memory in memory_set (checklist: 'memory removal and matched substitution
    experiments')."""
    baseline = score_fn(memory_set)
    out = []
    for m in memory_set:
        without = memory_set - {m}
        out.append(RemovalEffect(memory_id=m, score_with=baseline, score_without=score_fn(without)))
    return out


@dataclass
class SubstitutionEffect:
    """D_j^sub = S(f(x, M)) - S(f(x, M with m_j replaced by a matched substitute)) -- the
    'matched substitution' variant checklist 5.1 asks for alongside removal. Unlike removal,
    the memory slot stays occupied: a large substitution effect means *this memory's content*
    mattered, not merely that *some* memory occupied that slot (which pure removal cannot
    distinguish from a slot-presence effect)."""

    memory_id: str
    substitute_id: str
    score_with_original: float
    score_with_substitute: float

    @property
    def effect(self) -> float:
        return self.score_with_original - self.score_with_substitute


def memory_substitution_effects(score_fn: ScoreFn, memory_set: frozenset,
                                 substitutes: dict[str, str]) -> list[SubstitutionEffect]:
    """checklist 5.1: 'matched substitution experiments, controlling prompt length and position
    where practical.' `substitutes` maps each memory_id to a caller-chosen matched replacement
    (same length/position/type, etc.) -- the matching itself is the caller's responsibility,
    since this module has no prompt-construction path to match against ('where practical' is
    exactly this environment, where it currently is not)."""
    baseline = score_fn(memory_set)
    out = []
    for memory_id, substitute_id in substitutes.items():
        if memory_id not in memory_set:
            raise ValueError(f"substitute given for {memory_id!r}, which is not in memory_set")
        substituted = (memory_set - {memory_id}) | {substitute_id}
        out.append(SubstitutionEffect(memory_id=memory_id, substitute_id=substitute_id,
                                       score_with_original=baseline,
                                       score_with_substitute=score_fn(substituted)))
    return out


def bootstrap_effect_ci(score_fn: ScoreFn, memory_id: str, memory_set: frozenset,
                         rng: random.Random, *, n_boot: int = 100,
                         noise_fn: Callable[[random.Random], frozenset] | None = None,
                         ) -> tuple[float, float]:
    """Resample the *other* memories (checklist: 'estimate uncertainty') by optionally jittering
    the comparison set via `noise_fn` -- a caller-supplied way to perturb context (e.g. shuffle
    order, drop an unrelated memory) that should not change D_j if the attribution is stable.
    With no noise_fn, returns a degenerate point interval (deterministic score_fn)."""
    if noise_fn is None:
        effect = memory_removal_effects(score_fn, memory_set)
        d = next(e.effect for e in effect if e.memory_id == memory_id)
        return (d, d)
    samples = []
    for _ in range(n_boot):
        perturbed = noise_fn(rng) | {memory_id}
        baseline = score_fn(perturbed)
        without = score_fn(perturbed - {memory_id})
        samples.append(baseline - without)
    samples.sort()
    lo = samples[int(0.025 * len(samples))]
    hi = samples[int(0.975 * len(samples)) - 1]
    return (lo, max(lo, hi))


def rank_candidates(effects: list[RemovalEffect], cis: dict[str, tuple[float, float]], *,
                     abstain_threshold: float = 1e-9) -> list[RankedCandidate]:
    """checklist 5.1: 'rank causal candidates with effect sizes, confidence intervals, controls
    and scope' and 'implement abstention when attribution is weak, ambiguous, incomplete or
    unstable.' Abstains when the confidence interval straddles zero (ambiguous sign) or the
    effect is smaller than `abstain_threshold` (weak)."""
    out = []
    for e in effects:
        lo, hi = cis.get(e.memory_id, (e.effect, e.effect))
        straddles_zero = lo <= 0.0 <= hi and (lo, hi) != (0.0, 0.0)
        weak = abs(e.effect) < abstain_threshold
        abstain = straddles_zero or weak
        reason = ("confidence interval straddles zero (ambiguous sign)" if straddles_zero
                  else "effect below abstention threshold (weak)" if weak else "")
        out.append(RankedCandidate(memory_id=e.memory_id, effect=e.effect,
                                    confidence_interval=(lo, hi), abstain=abstain,
                                    abstain_reason=reason))
    return sorted(out, key=lambda c: abs(c.effect), reverse=True)


@dataclass
class BaselineComparison:
    """checklist 5.1: 'compare against existing leave-one-out CDM, activation frequency and
    random baselines.' `candidate_effects` and `baseline_effects` are both memory_id -> effect;
    this module does not compute the baseline itself (that is memory_fabric_labs's causal_replay
    leave-one-out CDM, reached only from integration/, never imported here directly)."""

    candidate_effects: dict[str, float]
    baseline_effects: dict[str, float]

    def agreement(self) -> float:
        """Spearman-free, dependency-free rank agreement: fraction of memory pairs ordered the
        same way by both methods. 1.0 = identical ranking, 0.5 = no better than chance."""
        ids = sorted(self.candidate_effects)
        if len(ids) < 2:
            return 1.0
        agree = total = 0
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                cand_order = self.candidate_effects[a] - self.candidate_effects[b]
                base_order = self.baseline_effects.get(a, 0.0) - self.baseline_effects.get(b, 0.0)
                if cand_order == 0 or base_order == 0:
                    continue
                total += 1
                if (cand_order > 0) == (base_order > 0):
                    agree += 1
        return agree / total if total else 1.0


def random_baseline(memory_set: frozenset, rng: random.Random) -> dict[str, float]:
    """checklist 5.1: 'random ... baselines.' Assigns each memory an effect drawn independently
    of the real scoring function, so a candidate method must beat this to mean anything."""
    return {m: rng.uniform(-1.0, 1.0) for m in memory_set}


def activation_frequency_baseline(traces: list[ExecutionTrace]) -> dict[str, float]:
    """checklist 5.1: 'activation frequency ... baselines.' Assigns each memory an effect equal
    to how many already-captured traces claim it among their memory_input_ids -- a naive
    'memories used more often must matter more causally' baseline. A real attribution method
    must beat this (per BaselineComparison.agreement()) to show it measures something beyond
    simple usage counting. This counts real trace data; it does not run the real leave-one-out
    CDM baseline this checklist item also names, which lives in memory_fabric_labs.causal_replay
    and is reached only from memory_fabric_neural.integration (not yet built, per ADR 0005)."""
    counts: dict[str, int] = {}
    for trace in traces:
        for memory_id in trace.memory_input_ids:
            counts[memory_id] = counts.get(memory_id, 0) + 1
    return {memory_id: float(count) for memory_id, count in counts.items()}
