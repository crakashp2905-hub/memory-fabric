"""NMO Phase III P0 (NMO-091): budgeted approximate Shapley values, gated on a baseline
(pairwise-interaction) justification -- validated on synthetic scoring functions where the
exact Shapley values are known analytically."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.provenance.shapley import (
    check_justification,
    compute_shapley_if_justified,
    shapley_value,
)


def _additive(contributions: dict[str, float]):
    def score(memory_set: frozenset) -> float:
        return sum(contributions.get(m, 0.0) for m in memory_set)
    return score


class ShapleyOnAdditiveFunctions(unittest.TestCase):
    """For a purely additive value function, the Shapley value of each player equals its own
    constant contribution exactly, regardless of ordering -- the textbook sanity check."""

    def test_shapley_value_matches_the_constant_contribution(self) -> None:
        score = _additive({"a": 3.0, "b": -2.0, "c": 5.0})
        rng = random.Random(0)
        value = shapley_value(score, "a", frozenset({"a", "b", "c"}), rng, budget=200)
        self.assertAlmostEqual(value, 3.0, places=1)


class JustificationGate(unittest.TestCase):
    def test_a_purely_additive_function_is_not_justified(self) -> None:
        score = _additive({"a": 3.0, "b": 2.0})
        result = check_justification(score, frozenset({"a", "b"}))
        self.assertFalse(result.justified)
        self.assertAlmostEqual(result.max_abs_interaction, 0.0)

    def test_an_and_gate_function_is_justified(self) -> None:
        def score(memory_set: frozenset) -> float:
            return 10.0 if {"a", "b"} <= memory_set else 0.0
        result = check_justification(score, frozenset({"a", "b"}))
        self.assertTrue(result.justified)

    def test_fewer_than_two_memories_is_never_justified(self) -> None:
        result = check_justification(lambda s: 0.0, frozenset({"a"}))
        self.assertFalse(result.justified)


class GatedEntryPoint(unittest.TestCase):
    def test_compute_shapley_returns_none_when_not_justified(self) -> None:
        score = _additive({"a": 3.0, "b": 2.0})
        values, justification = compute_shapley_if_justified(score, frozenset({"a", "b"}),
                                                               random.Random(0))
        self.assertIsNone(values)
        self.assertFalse(justification.justified)

    def test_compute_shapley_returns_values_when_justified(self) -> None:
        def score(memory_set: frozenset) -> float:
            return 10.0 if {"a", "b"} <= memory_set else 0.0
        values, justification = compute_shapley_if_justified(score, frozenset({"a", "b"}),
                                                               random.Random(0), budget=50)
        self.assertIsNotNone(values)
        self.assertTrue(justification.justified)
        self.assertEqual(set(values), {"a", "b"})


if __name__ == "__main__":
    unittest.main()
