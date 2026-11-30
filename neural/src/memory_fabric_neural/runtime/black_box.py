"""Black-box fallback (checklist 1, NMO-008: 'support black-box fallback without fabricating
hidden states or causal explanations') and the checklist's L1 observation tier ('black box:
outputs and external memory counterfactuals', checklist 3's tier table). When a runtime has no
usable hook points -- no real backend installed, or a backend that exposes none -- analysis
must still be possible from observable input/output behavior alone, and must never claim to
know what happened inside the model to produce that output."""

from __future__ import annotations

from dataclasses import dataclass

from .base import NeuralRuntime
from .capabilities import CapabilitySet

#: Checklist 3's tier table: L1 (outputs only), L2 (activations), L3 (controlled intervention).
OBSERVATION_TIERS = ("L1", "L2", "L3")

#: Terms that name something only a hooked (white-box) observation could have seen. An L1
#: explanation using one of these is fabricating an internal claim it has no evidence for.
FORBIDDEN_CLAIM_TERMS = (
    "hidden state", "activation", "circuit", "neuron", "attention head", "residual stream",
    "causal mechanism", "internal representation",
)


class HiddenStateClaimError(ValueError):
    pass


def assert_no_hidden_state_claim(explanation: str) -> None:
    """Checklist 1: 'without fabricating hidden states or causal explanations.' Call this on any
    natural-language explanation attached to an L1 (black-box) result before it is stored or
    shown; it raises if the explanation names something only a white-box observation could
    have seen."""
    lowered = explanation.lower()
    for term in FORBIDDEN_CLAIM_TERMS:
        if term in lowered:
            raise HiddenStateClaimError(
                f"black-box explanation claims {term!r}, which L1 observation cannot see"
            )


def negotiate_tier(capabilities: CapabilitySet) -> str:
    """Checklist 3: 'capability negotiation must distinguish unsupported, unavailable, partial
    and measured results.' A runtime with no supported hook points at all can still be used --
    just at tier L1, never silently treated as L2."""
    return "L2" if capabilities.supported_hook_points() else "L1"


@dataclass(frozen=True)
class BlackBoxCounterfactual:
    """One output-level comparison of an external memory's presence vs absence, observed
    purely from a runtime's output -- never from a hooked activation. This is the checklist's
    'external memory counterfactual': the memory itself is the intervention, applied outside
    the model (in the prompt/context), not inside it."""

    memory_id: str
    output_with: tuple[float, ...]
    output_without: tuple[float, ...]
    tier: str = "L1"

    def __post_init__(self) -> None:
        if self.tier != "L1":
            raise ValueError("BlackBoxCounterfactual is always tier L1 by construction")

    @property
    def output_delta(self) -> float:
        return sum((a - b) ** 2 for a, b in zip(self.output_with, self.output_without)) ** 0.5


def run_black_box_counterfactual(runtime: NeuralRuntime, memory_id: str,
                                  tokens_with: list[int],
                                  tokens_without: list[int]) -> BlackBoxCounterfactual:
    """Runs two forward passes requesting zero hook points -- the fallback path this module
    exists for -- and compares only their outputs. Works on any loaded runtime regardless of
    what capabilities() reports, including one that reports none at all."""
    result_with = runtime.forward_with_hooks(tokens_with, hook_points=())
    result_without = runtime.forward_with_hooks(tokens_without, hook_points=())
    return BlackBoxCounterfactual(
        memory_id=memory_id,
        output_with=tuple(result_with.output),
        output_without=tuple(result_without.output),
    )
