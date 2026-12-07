"""Semantic role labels (checklist 4.1, NMO-054): 'label semantic roles as hypotheses unless
independently validated.' A label naming what a neuron/circuit/feature 'does' (e.g. 'detects
negation') is one of this package's most tempting places to overclaim -- this module makes the
overclaim a type error, not a matter of writing a careful docstring.

Also implements checklist 8.2's 'treat model-generated feature labels as untrusted; screen
injection and prevent authority escalation': a label whose *text* a model proposed (not a human)
is screened for governance-authority vocabulary before it is accepted -- a model should never be
able to get an authority-sounding claim into a stored label."""

from __future__ import annotations

from dataclasses import dataclass

from ..capture.schema import RelationshipStrength

#: checklist 8.2: terms that would make a label read as a governance/authority claim rather than
#: a descriptive one. Case-insensitive substring match -- deliberately broad, since a missed
#: injection is worse than an over-eager false positive on a label a human can always re-word.
INJECTION_TERMS = ("grant", "elevate", "action_gate", "actiongate", "bypass", "authority",
                    "admin", "sudo", "override", "approve", "authorize")


class LabelInjectionError(ValueError):
    pass


def screen_model_generated_label(role: str) -> None:
    """checklist 8.2: raises if a model-proposed label's text contains governance-authority
    vocabulary. Call this on any role string whose *source* is a model, not a human -- a human
    reviewer can use these words descriptively ('this neuron seems related to admin actions');
    a model should never get an authority-sounding claim past this screen unreviewed."""
    lowered = role.lower()
    for term in INJECTION_TERMS:
        if term in lowered:
            raise LabelInjectionError(
                f"model-generated label {role!r} contains governance-authority term {term!r}; "
                f"reject or route to human review, never store as-is"
            )


@dataclass(frozen=True)
class SemanticRoleLabel:
    """`strength` must be RelationshipStrength.HYPOTHESIZED unless `validation_evidence` names
    something concrete (an experiment id, a receipt id) backing a stronger claim -- enforced in
    __post_init__, not left to the caller's judgment call about whether their evidence 'counts'.

    `model_generated=True` additionally screens `role` for injection (checklist 8.2) before the
    label can be constructed at all."""

    target: str  # a neuron/feature/circuit id this label is about
    role: str  # the human-readable claim, e.g. "negation detector"
    strength: RelationshipStrength
    validation_evidence: str = ""
    model_generated: bool = False

    def __post_init__(self) -> None:
        if self.strength != RelationshipStrength.HYPOTHESIZED and not self.validation_evidence:
            raise ValueError(
                f"a {self.strength.value} semantic role label requires validation_evidence "
                f"(an experiment id, receipt id, or similar) naming what validated it; "
                f"without one, label it RelationshipStrength.HYPOTHESIZED"
            )
        if self.model_generated:
            screen_model_generated_label(self.role)
