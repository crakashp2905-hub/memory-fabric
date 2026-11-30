"""NMO Phase II P0 (NMO-054): 'label semantic roles as hypotheses unless independently
validated' -- enforced structurally, not by convention."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.schema import RelationshipStrength
from memory_fabric_neural.profiling.semantic_roles import SemanticRoleLabel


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


if __name__ == "__main__":
    unittest.main()
