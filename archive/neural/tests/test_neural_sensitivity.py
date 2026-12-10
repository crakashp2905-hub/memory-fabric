"""NMO Phase VI P0 (checklist 8.2): sensitivity classification of every artifact kind this
package produces."""

from __future__ import annotations

import unittest

from memory_fabric_neural.provenance.sensitivity import (
    ARTIFACT_SENSITIVITY,
    SensitivityLevel,
    at_least,
    classify,
)


class Classification(unittest.TestCase):
    def test_raw_activations_and_traces_are_the_most_sensitive(self) -> None:
        self.assertEqual(classify("raw_activation"), SensitivityLevel.RESTRICTED)
        self.assertEqual(classify("execution_trace"), SensitivityLevel.RESTRICTED)

    def test_model_identity_is_public(self) -> None:
        self.assertEqual(classify("model_identity"), SensitivityLevel.PUBLIC)

    def test_an_unknown_artifact_kind_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            classify("not_a_real_artifact")

    def test_every_artifact_kind_this_package_produces_has_a_classification(self) -> None:
        expected = {"raw_activation", "execution_trace", "token_provenance", "neuron_stats",
                    "semantic_role_label", "fingerprint", "mechanistic_receipt", "model_identity"}
        self.assertEqual(set(ARTIFACT_SENSITIVITY), expected)


class Ordering(unittest.TestCase):
    def test_restricted_is_at_least_every_lower_level(self) -> None:
        for level in SensitivityLevel:
            self.assertTrue(at_least(SensitivityLevel.RESTRICTED, level))

    def test_public_is_not_at_least_restricted(self) -> None:
        self.assertFalse(at_least(SensitivityLevel.PUBLIC, SensitivityLevel.RESTRICTED))

    def test_a_level_is_at_least_itself(self) -> None:
        for level in SensitivityLevel:
            self.assertTrue(at_least(level, level))


if __name__ == "__main__":
    unittest.main()
