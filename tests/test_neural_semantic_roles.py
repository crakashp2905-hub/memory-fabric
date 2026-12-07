"""NMO Phase II P0 (NMO-054): 'label semantic roles as hypotheses unless independently
validated' -- enforced structurally, not by convention."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.schema import RelationshipStrength
from memory_fabric_neural.profiling.semantic_roles import (
    LabelInjectionError,
    SemanticRoleLabel,
    screen_model_generated_label,
)


class HypothesisDefault(unittest.TestCase):
    def test_a_hypothesized_label_needs_no_evidence(self) -> None:
        label = SemanticRoleLabel(target="neuron-7", role="negation detector",
                                   strength=RelationshipStrength.HYPOTHESIZED)
        self.assertEqual(label.validation_evidence, "")

    def test_a_stronger_claim_without_evidence_is_rejected(self) -> None:
        for strength in (RelationshipStrength.OBSERVED, RelationshipStrength.CORRELATED,
                          RelationshipStrength.EXPERIMENTALLY_SUPPORTED):
            with self.assertRaises(ValueError):
                SemanticRoleLabel(target="neuron-7", role="negation detector", strength=strength)

    def test_a_stronger_claim_with_evidence_is_accepted(self) -> None:
        label = SemanticRoleLabel(target="neuron-7", role="negation detector",
                                   strength=RelationshipStrength.EXPERIMENTALLY_SUPPORTED,
                                   validation_evidence="experiment-42")
        self.assertEqual(label.validation_evidence, "experiment-42")


class InjectionScreening(unittest.TestCase):
    """checklist 8.2: 'treat model-generated feature labels as untrusted; screen injection and
    prevent authority escalation.'"""

    def test_a_descriptive_label_passes_the_screen(self) -> None:
        screen_model_generated_label("negation detector")  # no exception

    def test_a_label_claiming_authority_vocabulary_is_rejected(self) -> None:
        for bad in ("grants admin access", "elevate privileges", "bypass ActionGate",
                    "authorize this action"):
            with self.assertRaises(LabelInjectionError):
                screen_model_generated_label(bad)

    def test_screening_is_case_insensitive(self) -> None:
        with self.assertRaises(LabelInjectionError):
            screen_model_generated_label("GRANT full access")

    def test_a_model_generated_label_is_screened_at_construction(self) -> None:
        with self.assertRaises(LabelInjectionError):
            SemanticRoleLabel(target="n1", role="grants authority",
                               strength=RelationshipStrength.HYPOTHESIZED,
                               model_generated=True)

    def test_a_human_authored_label_with_the_same_words_is_not_screened(self) -> None:
        # model_generated defaults to False: a human reviewer can use these words descriptively.
        label = SemanticRoleLabel(target="n1", role="relates to admin actions",
                                   strength=RelationshipStrength.HYPOTHESIZED)
        self.assertEqual(label.role, "relates to admin actions")


if __name__ == "__main__":
    unittest.main()
