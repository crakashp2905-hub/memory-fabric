"""NMO Phase II P0: neuron profiling (checklist 4.1), validated against synthetic traces with a
planted ground truth (one neuron always-zero, one always-high) -- the checklist's own 'detect
inactive / highly active neurons' bullet, checked before any real-model trace is ever profiled."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.capture.schema import SCHEMA_ID, ExecutionTrace
from memory_fabric_neural.profiling.stats import (
    bootstrap_ci,
    frequency_matched_control,
    magnitude_matched_control,
    neuron_stats,
    random_control_stats,
)


def _trace(values_per_token: list[list[float]]) -> ExecutionTrace:
    activations = [
        {"hook_point": "mlp_post", "layer": 0, "shape": [len(v)], "token_span": [i, i + 1], "values": v}
        for i, v in enumerate(values_per_token)
    ]
    return ExecutionTrace(schema_id=SCHEMA_ID, execution_id="e", tenant="t", model_digest="d",
                           tokens=list(range(len(values_per_token))), hook_points=("mlp_post",),
                           activations=activations)


class PlantedGroundTruth(unittest.TestCase):
    def setUp(self) -> None:
        rng = random.Random(1)
        # 3 neurons: index 0 always exactly 0.0, index 1 always exactly 5.0, index 2 noisy.
        self.traces = [_trace([[0.0, 5.0, rng.uniform(-1, 1)] for _ in range(4)]) for _ in range(3)]

    def test_the_always_zero_neuron_is_detected_as_fully_sparse(self) -> None:
        stats = {s.neuron: s for s in neuron_stats(self.traces, hook_point="mlp_post", layer=0)}
        self.assertEqual(stats[0].sparsity, 1.0)
        self.assertEqual(stats[0].mean, 0.0)

    def test_the_always_high_neuron_has_zero_variance_and_high_mean(self) -> None:
        stats = {s.neuron: s for s in neuron_stats(self.traces, hook_point="mlp_post", layer=0)}
        self.assertEqual(stats[1].mean, 5.0)
        self.assertEqual(stats[1].variance, 0.0)
        self.assertEqual(stats[1].sparsity, 0.0)

    def test_the_noisy_neuron_has_nonzero_variance(self) -> None:
        stats = {s.neuron: s for s in neuron_stats(self.traces, hook_point="mlp_post", layer=0)}
        self.assertGreater(stats[2].variance, 0.0)

    def test_sample_count_matches_tokens_times_traces(self) -> None:
        stats = neuron_stats(self.traces, hook_point="mlp_post", layer=0)
        self.assertEqual(stats[0].n, 4 * 3)


class RandomControlDestroysStructure(unittest.TestCase):
    def test_shuffled_control_mean_differs_from_the_real_per_neuron_mean(self) -> None:
        traces = [_trace([[0.0, 5.0, 0.0] for _ in range(4)])]
        rng = random.Random(0)
        real = {s.neuron: s for s in neuron_stats(traces, hook_point="mlp_post", layer=0)}
        control = {s.neuron: s for s in random_control_stats(traces, rng, hook_point="mlp_post", layer=0)}
        # The real always-zero neuron (index 0) has mean 0; after shuffling across neurons
        # (mixing in the always-5.0 column) its control mean should no longer be exactly 0.
        self.assertNotEqual(real[0].mean, control[0].mean)


class Bootstrap(unittest.TestCase):
    def test_confidence_interval_contains_the_true_constant_mean(self) -> None:
        rng = random.Random(0)
        values = [5.0] * 50
        lo, hi = bootstrap_ci(values, rng)
        self.assertLessEqual(lo, 5.0)
        self.assertGreaterEqual(hi, 5.0)

    def test_confidence_interval_widens_with_more_variance(self) -> None:
        rng = random.Random(0)
        tight = bootstrap_ci([5.0, 5.0, 5.0, 5.0], rng)
        rng2 = random.Random(0)
        wide = bootstrap_ci([0.0, 10.0, 0.0, 10.0], rng2)
        self.assertLess(tight[1] - tight[0], wide[1] - wide[0])

    def test_empty_input_does_not_crash(self) -> None:
        self.assertEqual(bootstrap_ci([], random.Random(0)), (0.0, 0.0))


class MatchedControls(unittest.TestCase):
    """checklist 4.1/4.2 (NMO-053/NMO-074): frequency- and magnitude-matched controls, unlike
    random_control_stats's shuffle-to-destroy approach, pick a real other neuron matched on the
    relevant statistic -- an effect that reappears there was never specific to the target."""

    def setUp(self) -> None:
        # 4 neurons: 0 sparse+low (target), 1 sparse+low (its frequency+magnitude match),
        # 2 dense+high, 3 dense+high (a worse match for neuron 0 on both statistics).
        traces = [_trace([[0.0, 0.0, 9.0, 9.0] for _ in range(2)]
                          + [[1.0, 1.0, 10.0, 10.0] for _ in range(8)])]
        self.stats = {s.neuron: s for s in neuron_stats(traces, hook_point="mlp_post", layer=0)}
        self.population = list(self.stats.values())

    def test_frequency_matched_control_picks_the_closest_sparsity_not_the_target(self) -> None:
        match = frequency_matched_control(self.stats[0], self.population)
        self.assertNotEqual((match.neuron, match.layer, match.hook_point),
                             (self.stats[0].neuron, self.stats[0].layer, self.stats[0].hook_point))
        self.assertEqual(match.neuron, 1)

    def test_magnitude_matched_control_picks_the_closest_mean_not_the_target(self) -> None:
        match = magnitude_matched_control(self.stats[2], self.population)
        self.assertEqual(match.neuron, 3)

    def test_an_empty_population_raises_rather_than_returning_something_wrong(self) -> None:
        with self.assertRaises(ValueError):
            frequency_matched_control(self.stats[0], [self.stats[0]])
        with self.assertRaises(ValueError):
            magnitude_matched_control(self.stats[0], [self.stats[0]])


if __name__ == "__main__":
    unittest.main()
