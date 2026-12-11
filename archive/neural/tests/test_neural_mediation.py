"""NMO Phase III P0 (NMO-089/090): memory-to-feature interaction (I_ji), mediation ratio, and
negative/redundant/conflicting/synergistic contribution classification -- validated on synthetic
scoring/component functions with planted mediation and interaction structure."""

from __future__ import annotations

import unittest

from memory_fabric_neural.provenance.mediation import (
    CONFLICTING,
    INDEPENDENT,
    NEGATIVE,
    REDUNDANT,
    SYNERGISTIC,
    classify_single_contribution,
    mediation_ratio,
    memory_to_feature_interaction,
    pairwise_interaction,
)


def _additive(contributions: dict[str, float]):
    def score(memory_set: frozenset) -> float:
        return sum(contributions.get(m, 0.0) for m in memory_set)
    return score


class MemoryToFeatureInteraction(unittest.TestCase):
    def test_i_ji_equals_the_planted_component_contribution(self) -> None:
        # component_effect_fn: only memory "a" feeds this component, contributing 3.0.
        component_effect = _additive({"a": 3.0, "b": 0.0})
        effects = memory_to_feature_interaction(component_effect, frozenset({"a", "b"}))
        by_id = {e.memory_id: e.effect for e in effects}
        self.assertAlmostEqual(by_id["a"], 3.0)
        self.assertAlmostEqual(by_id["b"], 0.0)


class MediationRatio(unittest.TestCase):
    def test_full_mediation_ratio_is_one(self) -> None:
        self.assertAlmostEqual(mediation_ratio(d_j=4.0, i_ji=4.0), 1.0)

    def test_partial_mediation(self) -> None:
        self.assertAlmostEqual(mediation_ratio(d_j=4.0, i_ji=2.0), 0.5)

    def test_zero_memory_effect_gives_zero_ratio_not_a_crash(self) -> None:
        self.assertEqual(mediation_ratio(d_j=0.0, i_ji=5.0), 0.0)


class SingleContributionClassification(unittest.TestCase):
    def test_a_negative_effect_is_classified_negative(self) -> None:
        self.assertEqual(classify_single_contribution(-1.0), NEGATIVE)

    def test_a_positive_effect_is_classified_positive(self) -> None:
        self.assertEqual(classify_single_contribution(2.0), "positive")


class PairwiseInteractionClassification(unittest.TestCase):
    def test_two_memories_with_opposite_sign_effects_are_conflicting(self) -> None:
        score = _additive({"a": 3.0, "b": -3.0})
        interaction = pairwise_interaction(score, "a", "b", frozenset({"a", "b"}))
        self.assertEqual(interaction.classify(), CONFLICTING)

    def test_purely_additive_memories_are_independent(self) -> None:
        score = _additive({"a": 3.0, "b": 2.0})
        interaction = pairwise_interaction(score, "a", "b", frozenset({"a", "b"}))
        self.assertEqual(interaction.classify(), INDEPENDENT)
        self.assertAlmostEqual(interaction.interaction, 0.0)

    def test_overlapping_redundant_memories_show_less_than_additive_joint_effect(self) -> None:
        # a and b both "say the same thing": removing either alone costs 3, but removing both
        # together only costs 3 (not 6) because the information was redundant.
        def score(memory_set: frozenset) -> float:
            return 3.0 if ("a" in memory_set or "b" in memory_set) else 0.0

        interaction = pairwise_interaction(score, "a", "b", frozenset({"a", "b"}))
        self.assertEqual(interaction.classify(), REDUNDANT)

    def test_synergistic_and_gate_memories_are_classified_synergistic(self) -> None:
        # an AND-gate: the score needs *both* present, so removing either one alone already
        # causes the same full loss as removing both -- d_j == d_k == d_joint, giving a
        # negative interaction under the removal-from-full-set D_j convention (see
        # PairwiseInteraction.interaction's docstring for why the sign is not the naive one).
        def score(memory_set: frozenset) -> float:
            return 10.0 if {"a", "b"} <= memory_set else 0.0

        interaction = pairwise_interaction(score, "a", "b", frozenset({"a", "b"}))
        self.assertEqual(interaction.classify(), SYNERGISTIC)
        self.assertLess(interaction.interaction, 0.0)
        self.assertEqual(interaction.d_j, interaction.d_k)
        self.assertEqual(interaction.d_j, interaction.d_joint)


if __name__ == "__main__":
    unittest.main()
