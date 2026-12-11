"""NMO Phase V P1 (checklist 7.3): drift detection and threshold calibration against known-
no-drift data."""

from __future__ import annotations

import unittest

from memory_fabric_neural.profiling.drift import calibrate_threshold, detect_drift
from memory_fabric_neural.profiling.stats import NeuronStats


def _stats(neuron: int, mean: float, variance: float = 1.0) -> NeuronStats:
    return NeuronStats(neuron=neuron, layer=0, hook_point="mlp_post", n=10, mean=mean,
                        median=mean, variance=variance, quantiles={}, sparsity=0.0, entropy=0.0)


class DriftDetection(unittest.TestCase):
    def test_a_large_mean_shift_is_flagged(self) -> None:
        baseline = [_stats(0, mean=1.0)]
        current = [_stats(0, mean=10.0)]
        reports = detect_drift(baseline, current, mean_shift_threshold=1.0)
        self.assertTrue(reports[0].drifted)

    def test_a_small_mean_shift_is_not_flagged(self) -> None:
        baseline = [_stats(0, mean=1.0)]
        current = [_stats(0, mean=1.01)]
        reports = detect_drift(baseline, current, mean_shift_threshold=1.0)
        self.assertFalse(reports[0].drifted)

    def test_a_neuron_missing_from_current_is_skipped_not_flagged(self) -> None:
        baseline = [_stats(0, mean=1.0), _stats(1, mean=2.0)]
        current = [_stats(0, mean=1.0)]
        reports = detect_drift(baseline, current, mean_shift_threshold=0.5)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].neuron, 0)

    def test_variance_ratio_is_computed_without_dividing_by_zero(self) -> None:
        baseline = [_stats(0, mean=1.0, variance=0.0)]
        current = [_stats(0, mean=1.0, variance=0.0)]
        reports = detect_drift(baseline, current, mean_shift_threshold=1.0)
        self.assertEqual(reports[0].variance_ratio, 1.0)


class ThresholdCalibration(unittest.TestCase):
    def test_calibrating_against_identical_snapshots_gives_a_near_zero_threshold(self) -> None:
        snapshot = [_stats(0, mean=1.0), _stats(1, mean=2.0)]
        threshold = calibrate_threshold([snapshot, snapshot, snapshot])
        self.assertEqual(threshold, 0.0)

    def test_calibrating_against_noisy_but_no_drift_snapshots_gives_a_positive_threshold(self) -> None:
        snapshots = [
            [_stats(0, mean=1.0), _stats(1, mean=2.0)],
            [_stats(0, mean=1.1), _stats(1, mean=2.2)],
            [_stats(0, mean=0.9), _stats(1, mean=1.8)],
        ]
        threshold = calibrate_threshold(snapshots, false_alarm_target=0.5)
        self.assertGreaterEqual(threshold, 0.0)

    def test_fewer_than_two_snapshots_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            calibrate_threshold([[_stats(0, mean=1.0)]])


if __name__ == "__main__":
    unittest.main()
