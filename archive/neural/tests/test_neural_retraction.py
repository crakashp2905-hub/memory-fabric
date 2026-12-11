"""NMO Phase IV P0 (checklist 6.4, NMO-133/136/139/142): mechanistic retraction verification --
baseline influence (reusing attribution.py's D_j), multi-condition comparison, residual-
influence estimation with a false-alarm rate, and the weight-unlearning claim guard."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.provenance.receipts import SCHEMA_ID, MechanisticReceipt
from memory_fabric_neural.provenance.retraction import (
    FORBIDDEN_CLAIM_TERMS,
    WeightUnlearningClaimError,
    assert_no_weight_unlearning_claim,
    compare_conditions,
    measure_baseline_influence,
    residual_influence,
)


def _additive(contributions: dict[str, float]):
    def score(memory_set: frozenset) -> float:
        return sum(contributions.get(m, 0.0) for m in memory_set)
    return score


class BaselineInfluence(unittest.TestCase):
    def test_measures_the_same_value_as_d_j_for_that_memory(self) -> None:
        score = _additive({"a": 4.0, "b": 1.0})
        influence = measure_baseline_influence(score, "a", frozenset({"a", "b"}))
        self.assertAlmostEqual(influence, 4.0)


class ConditionComparison(unittest.TestCase):
    def test_compares_an_arbitrary_number_of_named_conditions(self) -> None:
        score = _additive({"stale": 5.0, "corrected": 1.0})
        results = compare_conditions(score, {
            "stale_context": frozenset({"stale"}),
            "clean_context": frozenset(),
            "corrected_evidence": frozenset({"corrected"}),
            "no_evidence": frozenset(),
        })
        self.assertEqual(results["stale_context"], 5.0)
        self.assertEqual(results["clean_context"], 0.0)
        self.assertEqual(results["corrected_evidence"], 1.0)
        self.assertEqual(results["no_evidence"], 0.0)


class ResidualInfluence(unittest.TestCase):
    def test_no_residual_influence_when_corrected_matches_no_evidence(self) -> None:
        score = _additive({"a": 1.0})
        rng = random.Random(0)
        estimate = residual_influence(
            score, corrected_condition=frozenset(), no_evidence_condition=frozenset(),
            null_control_conditions=[frozenset(), frozenset()], rng=rng,
        )
        self.assertEqual(estimate.estimate, 0.0)

    def test_real_residual_influence_is_detected_against_null_controls(self) -> None:
        # "corrected" still carries some leftover influence; null controls (also "no evidence"
        # in substance) should show ~0, so the real estimate stands out.
        score = _additive({"leftover": 3.0})
        rng = random.Random(0)
        estimate = residual_influence(
            score, corrected_condition=frozenset({"leftover"}),
            no_evidence_condition=frozenset(),
            null_control_conditions=[frozenset() for _ in range(10)],
            rng=rng,
        )
        self.assertAlmostEqual(estimate.estimate, 3.0)
        self.assertEqual(estimate.false_alarm_rate, 0.0)  # no null control matches this magnitude

    def test_false_alarm_rate_is_nonzero_when_null_controls_also_show_the_effect(self) -> None:
        score = _additive({"leftover": 3.0, "noise": 3.0})
        rng = random.Random(0)
        estimate = residual_influence(
            score, corrected_condition=frozenset({"leftover"}),
            no_evidence_condition=frozenset(),
            null_control_conditions=[frozenset({"noise"}) for _ in range(5)],
            rng=rng,
        )
        self.assertEqual(estimate.false_alarm_rate, 1.0)  # every null control matches magnitude

    def test_no_null_controls_gives_a_degenerate_but_defined_interval(self) -> None:
        score = _additive({"a": 1.0})
        rng = random.Random(0)
        estimate = residual_influence(
            score, corrected_condition=frozenset({"a"}), no_evidence_condition=frozenset(),
            null_control_conditions=[], rng=rng,
        )
        self.assertEqual(estimate.confidence_interval, (1.0, 1.0))
        self.assertEqual(estimate.false_alarm_rate, 0.0)


class WeightUnlearningGuard(unittest.TestCase):
    def test_every_forbidden_term_is_rejected(self) -> None:
        for term in FORBIDDEN_CLAIM_TERMS:
            with self.assertRaises(WeightUnlearningClaimError):
                assert_no_weight_unlearning_claim(f"we observed {term} after retraction")

    def test_a_behavioural_claim_without_forbidden_terms_passes(self) -> None:
        assert_no_weight_unlearning_claim("output no longer references the retracted memory")

    def test_mechanistic_receipt_rejects_a_weight_unlearning_claim_at_construction(self) -> None:
        with self.assertRaises(WeightUnlearningClaimError):
            MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1",
                               claim="weight unlearning confirmed", confidence=0.9)

    def test_mechanistic_receipt_accepts_a_properly_scoped_behavioural_claim(self) -> None:
        MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1",
                           claim="no behavioural trace of the retracted memory in this session",
                           confidence=0.9)


if __name__ == "__main__":
    unittest.main()
