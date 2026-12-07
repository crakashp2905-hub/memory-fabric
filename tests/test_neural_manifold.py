"""NMO Phase II P0 (NMO-075): off-manifold / distribution-shift / collateral-degradation
detection."""

from __future__ import annotations

import unittest

from memory_fabric_neural.causality.manifold import collateral_degradation, z_scores
from memory_fabric_neural.profiling.stats import NeuronStats


def _stats(neuron: int, mean: float, variance: float) -> NeuronStats:
    return NeuronStats(neuron=neuron, layer=0, hook_point="mlp_post", n=10, mean=mean,
                        median=mean, variance=variance, quantiles={}, sparsity=0.0, entropy=0.0)


class ZScoreDetection(unittest.TestCase):
    def test_a_value_near_the_mean_is_not_off_manifold(self) -> None:
        stats = {0: _stats(0, mean=5.0, variance=1.0)}
        verdicts = z_scores([5.1], stats)
        self.assertFalse(verdicts[0].off_manifold)

    def test_a_value_far_from_the_mean_is_off_manifold(self) -> None:
        stats = {0: _stats(0, mean=5.0, variance=1.0)}
        verdicts = z_scores([50.0], stats)
        self.assertTrue(verdicts[0].off_manifold)
        self.assertGreater(verdicts[0].z_score, 3.0)

    def test_a_zero_variance_neuron_flags_any_deviation(self) -> None:
        stats = {0: _stats(0, mean=0.0, variance=0.0)}
        self.assertTrue(z_scores([1.0], stats)[0].off_manifold)
        self.assertFalse(z_scores([0.0], stats)[0].off_manifold)

    def test_an_unknown_neuron_with_no_reference_stats_is_treated_as_off_manifold(self) -> None:
        verdicts = z_scores([1.0, 2.0], {0: _stats(0, mean=1.0, variance=1.0)})
        self.assertFalse(verdicts[0].off_manifold)
        self.assertTrue(verdicts[1].off_manifold)  # neuron 1 has no stats entry

    def test_threshold_is_configurable(self) -> None:
        stats = {0: _stats(0, mean=0.0, variance=1.0)}
        self.assertFalse(z_scores([2.5], stats, threshold=5.0)[0].off_manifold)
        self.assertTrue(z_scores([2.5], stats, threshold=1.0)[0].off_manifold)


class CollateralDegradation(unittest.TestCase):
    def test_an_effect_above_the_noise_floor_counts_as_collateral_degradation(self) -> None:
        self.assertTrue(collateral_degradation(1.0, baseline_noise_floor=0.1))

    def test_an_effect_within_the_noise_floor_does_not(self) -> None:
        self.assertFalse(collateral_degradation(0.05, baseline_noise_floor=0.1))


if __name__ == "__main__":
    unittest.main()
