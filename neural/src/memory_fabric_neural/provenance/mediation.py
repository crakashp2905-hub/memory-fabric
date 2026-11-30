"""Memory-to-feature interaction, controlled mediation, and contribution classification
(checklist 5.1, NMO-089/090). Uses the checklist's own notation:

    C_i(M) = S(f(x,M)) - S(f(x,M; do(a_i=b)))      -- component i's effect, given memory set M
    D_j    = S(f(x,M)) - S(f(x,M without m_j))      -- memory j's removal effect (attribution.py)
    I_ji   = C_i(M) - C_i(M without m_j)            -- how much removing memory j changes
                                                        component i's own effect: this module.

I_ji reuses attribution.memory_removal_effects verbatim -- it is the exact same computation
with a component-effect function in place of a plain output-score function, so no new math is
introduced for it, only the correct function to plug in."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .attribution import RemovalEffect, memory_removal_effects

ComponentEffectFn = Callable[[frozenset], float]


def memory_to_feature_interaction(component_effect_fn: ComponentEffectFn,
                                   memory_set: frozenset) -> list[RemovalEffect]:
    """checklist 5.1 NMO-089: I_ji for every memory in memory_set against one component i,
    whose effect is `component_effect_fn`."""
    return memory_removal_effects(component_effect_fn, memory_set)


def mediation_ratio(d_j: float, i_ji: float) -> float:
    """checklist 5.1: 'controlled mediation experiments.' How much of a memory's effect on the
    final score (D_j) is accounted for by its effect on one component (I_ji). 1.0 means the
    component fully mediates the memory's effect; 0.0 means the component carries none of it.
    Returns 0.0 (not NaN) when D_j itself is zero -- there is nothing to mediate."""
    if d_j == 0.0:
        return 0.0
    return i_ji / d_j


Classification = str  # one of the four below, kept as str for easy JSON/receipt serialization

NEGATIVE = "negative"
REDUNDANT = "redundant"
CONFLICTING = "conflicting"
SYNERGISTIC = "synergistic"
INDEPENDENT = "independent"


def classify_single_contribution(effect: float) -> Classification:
    """checklist 5.1 NMO-090: a memory with a negative D_j was actively harmful to the score --
    removing it improved the outcome."""
    return NEGATIVE if effect < 0 else "positive"


@dataclass(frozen=True)
class PairwiseInteraction:
    memory_j: str
    memory_k: str
    d_j: float
    d_k: float
    d_joint: float  # removal effect of removing both j and k together

    @property
    def interaction(self) -> float:
        """d_j/d_k/d_joint are all *removal-from-the-full-set* effects (checklist D_j notation),
        not standalone values -- so the sign here is the opposite of the usual value-function
        interaction index. A memory pair that is REDUNDANT (either alone already covers the
        other) has small d_j and d_k (removing just one barely hurts, the other compensates)
        but a large d_joint (removing both loses everything) -- positive interaction. A pair
        that is jointly SYNERGISTIC/required (an AND-gate: removing *either one* already causes
        the full loss) has d_j == d_k == d_joint -- interaction is negative (d_joint does not
        exceed either individual removal, let alone their sum)."""
        return self.d_joint - (self.d_j + self.d_k)

    def classify(self, *, epsilon: float = 1e-9) -> Classification:
        """checklist 5.1 NMO-090: negative/redundant/conflicting/synergistic. Conflicting takes
        priority over the magnitude comparison -- two memories pulling the score in opposite
        directions is itself the finding, regardless of how their joint removal compares."""
        if (self.d_j < -epsilon and self.d_k > epsilon) or (self.d_j > epsilon and self.d_k < -epsilon):
            return CONFLICTING
        if abs(self.interaction) <= epsilon:
            return INDEPENDENT
        if self.interaction > epsilon:
            return REDUNDANT
        return SYNERGISTIC


def pairwise_interaction(score_fn: Callable[[frozenset], float], memory_j: str, memory_k: str,
                          memory_set: frozenset) -> PairwiseInteraction:
    baseline = score_fn(memory_set)
    d_j = baseline - score_fn(memory_set - {memory_j})
    d_k = baseline - score_fn(memory_set - {memory_k})
    d_joint = baseline - score_fn(memory_set - {memory_j, memory_k})
    return PairwiseInteraction(memory_j, memory_k, d_j, d_k, d_joint)
