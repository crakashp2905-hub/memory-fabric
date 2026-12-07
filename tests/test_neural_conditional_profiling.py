"""NMO Phase II P0 (NMO-049): conditional activation, selectivity, co-activation, correlation
and mutual information -- validated on synthetic traces with a planted condition-selective
neuron and a known correlated pair, before trusting this on a real model's labeled task set."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.schema import SCHEMA_ID, ExecutionTrace
from memory_fabric_neural.profiling.conditional import (
    collect_samples_by_condition,
    conditional_means,
    detect_candidate_polysemantic_neurons,
    detect_task_sensitive_neurons,
    mutual_information,
    pearson_correlation,
    selectivity,
)


def _trace(values_per_token: list[list[float]]) -> ExecutionTrace:
    activations = [
        {"hook_point": "mlp_post", "layer": 0, "shape": [len(v)], "token_span": [i, i + 1], "values": v}
        for i, v in enumerate(values_per_token)
    ]
    return ExecutionTrace(schema_id=SCHEMA_ID, execution_id="e", tenant="t", model_digest="d",
                           tokens=list(range(len(values_per_token))), hook_points=("mlp_post",),
                           activations=activations)


class PlantedSelectivity(unittest.TestCase):
    def setUp(self) -> None:
        # neuron 0 fires high (5.0) only under "positive", near zero under "negative"/"neutral".
        self.traces_by_condition = {
            "positive": [_trace([[5.0, 1.0]] * 3)],
            "negative": [_trace([[0.0, 1.0]] * 3)],
            "neutral": [_trace([[0.1, 1.0]] * 3)],
        }

    def test_the_planted_neuron_scores_highly_selective(self) -> None:
        samples = collect_samples_by_condition(self.traces_by_condition, hook_point="mlp_post", layer=0)
        means = conditional_means(samples)
        self.assertGreater(selectivity(means, neuron=0), 0.8)

    def test_a_non_selective_neuron_scores_low(self) -> None:
        samples = collect_samples_by_condition(self.traces_by_condition, hook_point="mlp_post", layer=0)
        means = conditional_means(samples)
        self.assertLess(abs(selectivity(means, neuron=1)), 0.1)  # neuron 1 is 1.0 everywhere

    def test_a_single_condition_with_nonzero_mean_is_maximally_selective(self) -> None:
        means = {"only": [5.0]}
        self.assertEqual(selectivity(means, neuron=0), 1.0)


class CorrelationAndMutualInformation(unittest.TestCase):
    def test_identical_vectors_correlate_perfectly(self) -> None:
        a = [1.0, 2.0, 3.0, 4.0, 5.0]
        self.assertAlmostEqual(pearson_correlation(a, list(a)), 1.0)

    def test_inverted_vectors_anticorrelate(self) -> None:
        a = [1.0, 2.0, 3.0, 4.0, 5.0]
        b = [5.0, 4.0, 3.0, 2.0, 1.0]
        self.assertAlmostEqual(pearson_correlation(a, b), -1.0)

    def test_a_constant_vector_has_zero_correlation_not_a_crash(self) -> None:
        a = [1.0, 2.0, 3.0]
        b = [5.0, 5.0, 5.0]
        self.assertEqual(pearson_correlation(a, b), 0.0)

    def test_mismatched_lengths_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            pearson_correlation([1.0, 2.0], [1.0])

    def test_identical_vectors_have_positive_mutual_information(self) -> None:
        a = [0.0, 1.0, 2.0, 3.0, 4.0, 0.0, 1.0, 2.0, 3.0, 4.0]
        mi = mutual_information(a, list(a))
        self.assertGreater(mi, 0.0)

    def test_mutual_information_is_nonnegative(self) -> None:
        a = [0.0, 1.0, 2.0, 3.0, 4.0, 1.0, 3.0, 0.0, 2.0, 4.0]
        b = [4.0, 1.0, 0.0, 2.0, 3.0, 0.0, 2.0, 4.0, 1.0, 3.0]
        self.assertGreaterEqual(mutual_information(a, b), -1e-9)


class TaskAndContextSensitiveDetection(unittest.TestCase):
    """checklist 4.1 (NMO-050): 'detect task-sensitive, context-sensitive neurons.' Built on
    the same conditional-means machinery as NMO-049's selectivity(), with planted ground truth
    showing a selective neuron is flagged and a neuron constant across conditions is not."""

    def test_a_planted_condition_selective_neuron_is_flagged(self) -> None:
        means = {"positive": [5.0, 1.0], "negative": [0.0, 1.0], "neutral": [0.1, 1.0]}
        flagged = detect_task_sensitive_neurons(means, threshold=0.5)
        self.assertIn(0, flagged)
        self.assertNotIn(1, flagged)

    def test_threshold_controls_how_strict_the_flag_is(self) -> None:
        means = {"a": [3.0], "b": [2.0]}  # selectivity = (3-2)/(3+2) = 0.2
        self.assertEqual(detect_task_sensitive_neurons(means, threshold=0.5), [])
        self.assertEqual(detect_task_sensitive_neurons(means, threshold=0.1), [0])


class CandidatePolysemanticDetection(unittest.TestCase):
    """checklist 4.1 (NMO-050): 'candidate polysemantic neurons.' Deliberately independent of
    selectivity() -- a single-condition specialist has high selectivity and exactly one active
    condition, so it is never flagged here; a neuron comparably strong under several distinct
    conditions is."""

    def test_a_single_condition_specialist_is_not_flagged(self) -> None:
        means = {"a": [10.0], "b": [0.0], "c": [0.1]}
        self.assertEqual(detect_candidate_polysemantic_neurons(means), [])

    def test_a_neuron_strong_under_two_distinct_conditions_is_flagged(self) -> None:
        means = {"a": [10.0], "b": [9.0], "c": [0.1]}
        self.assertEqual(detect_candidate_polysemantic_neurons(means), [0])

    def test_min_active_conditions_can_require_a_third(self) -> None:
        means = {"a": [10.0], "b": [9.0], "c": [8.0]}
        self.assertEqual(detect_candidate_polysemantic_neurons(means, min_active_conditions=3), [0])
        means_two_only = {"a": [10.0], "b": [9.0], "c": [0.0]}
        self.assertEqual(
            detect_candidate_polysemantic_neurons(means_two_only, min_active_conditions=3), [])

    def test_an_all_zero_neuron_does_not_crash(self) -> None:
        means = {"a": [0.0], "b": [0.0]}
        self.assertEqual(detect_candidate_polysemantic_neurons(means), [])


if __name__ == "__main__":
    unittest.main()
