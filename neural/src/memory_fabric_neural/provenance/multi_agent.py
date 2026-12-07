"""Multi-agent mechanistic analysis (checklist 7.2, P1): compare how multiple agents (distinct
execution contexts, each with its own score function) interpret the same evidence, and detect
unsupported amplification -- apparent agreement that comes from shared priors rather than
independent verification. Reuses attribution.py's D_j math per agent; the only new logic is the
cross-agent comparison."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .attribution import memory_removal_effects

ScoreFn = Callable[[frozenset], float]


@dataclass(frozen=True)
class AgentInterpretation:
    agent_id: str
    memory_id: str
    effect: float


def trace_shared_memory(agent_scores: dict[str, ScoreFn], memory_id: str,
                         memory_set: frozenset) -> list[AgentInterpretation]:
    """checklist 7.2: 'trace shared, paraphrased and derived memories across model/agent
    execution IDs' and 'compare interpretation of identical evidence.' One D_j per agent for
    the same memory and the same evidence set."""
    out = []
    for agent_id, score in agent_scores.items():
        effects = memory_removal_effects(score, memory_set)
        effect = next(e.effect for e in effects if e.memory_id == memory_id)
        out.append(AgentInterpretation(agent_id, memory_id, effect))
    return out


@dataclass(frozen=True)
class AmplificationVerdict:
    memory_id: str
    agent_agreement: float  # fraction of agent pairs whose effects have the same sign
    mean_effect: float
    amplification_suspected: bool


def detect_unsupported_amplification(interpretations: list[AgentInterpretation], *,
                                      independent_baseline_effect: float | None,
                                      agreement_threshold: float = 0.9,
                                      tolerance: float = 1e-9) -> AmplificationVerdict:
    """checklist 7.2: 'investigate unsupported amplification ... and apparent consensus from
    shared priors.' High cross-agent agreement is only evidence of *independent* verification
    if it matches an independent baseline (e.g. a scorer with no shared prior); when nearly
    every agent agrees but the group's mean effect is far from that baseline, the agreement
    looks like amplification of a shared prior, not independent corroboration."""
    if not interpretations:
        raise ValueError("need at least one agent interpretation")
    signs = [1 if i.effect > tolerance else (-1 if i.effect < -tolerance else 0)
             for i in interpretations]
    pairs = [(a, b) for idx, a in enumerate(signs) for b in signs[idx + 1:]]
    agreement = (sum(1 for a, b in pairs if a == b) / len(pairs)) if pairs else 1.0
    mean_effect = sum(i.effect for i in interpretations) / len(interpretations)

    amplification_suspected = False
    if independent_baseline_effect is not None and agreement >= agreement_threshold:
        amplification_suspected = abs(mean_effect - independent_baseline_effect) > tolerance * 10 \
            and abs(mean_effect) > abs(independent_baseline_effect)

    return AmplificationVerdict(interpretations[0].memory_id, agreement, mean_effect,
                                 amplification_suspected)


def common_mode_error_rate(agent_errors: dict[str, bool]) -> float:
    """checklist 7.2: 'investigate ... common-mode model errors.' Given a per-agent boolean
    (did this agent err on the same task), returns the fraction that erred -- a crude but
    well-defined starting point: 1.0 means every agent failed identically (a common-mode
    failure), 0.0 means none did."""
    if not agent_errors:
        return 0.0
    return sum(1 for erred in agent_errors.values() if erred) / len(agent_errors)
