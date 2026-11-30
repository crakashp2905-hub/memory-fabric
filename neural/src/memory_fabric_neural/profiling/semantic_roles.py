"""Semantic role labels (checklist 4.1, NMO-054): 'label semantic roles as hypotheses unless
independently validated.' A label naming what a neuron/circuit/feature 'does' (e.g. 'detects
negation') is one of this package's most tempting places to overclaim -- this module makes the
overclaim a type error, not a matter of writing a careful docstring."""

from __future__ import annotations

from dataclasses import dataclass

from ..capture.schema import RelationshipStrength


@dataclass(frozen=True)
class SemanticRoleLabel:
    """`strength` must be RelationshipStrength.HYPOTHESIZED unless `validation_evidence` names
    something concrete (an experiment id, a receipt id) backing a stronger claim -- enforced in
    __post_init__, not left to the caller's judgment call about whether their evidence 'counts'."""

    target: str  # a neuron/feature/circuit id this label is about
    role: str  # the human-readable claim, e.g. "negation detector"
    strength: RelationshipStrength
    validation_evidence: str = ""

    def __post_init__(self) -> None:
        if self.strength != RelationshipStrength.HYPOTHESIZED and not self.validation_evidence:
            raise ValueError(
                f"a {self.strength.value} semantic role label requires validation_evidence "
                f"(an experiment id, receipt id, or similar) naming what validated it; "
                f"without one, label it RelationshipStrength.HYPOTHESIZED"
            )
