"""NMO Phase I P0 (NMO-034): bounded capture -- streaming/selective capture, sampling, bounded
buffers, top-k retention, precision policy."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.capture.bounded import CapturePolicy, apply_capture_policy
from memory_fabric_neural.capture.recorder import ActivationRecorder
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime


class PolicyValidation(unittest.TestCase):
    def test_sample_rate_out_of_range_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CapturePolicy(sample_rate=1.5)
        with self.assertRaises(ValueError):
            CapturePolicy(sample_rate=-0.1)

    def test_unknown_precision_policy_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CapturePolicy(precision="half")


class BoundedBuffer(unittest.TestCase):
    def setUp(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=3)
        rt.load()
        self.trace = ActivationRecorder(rt, tenant="t").record(
            [1, 2, 3], ("residual_stream", "mlp_post"))
        self.assertEqual(len(self.trace.activations), 3 * 3 * 2)  # layers*tokens*hooks

    def test_max_buffer_caps_the_activation_count(self) -> None:
        bounded = apply_capture_policy(self.trace, CapturePolicy(max_buffer=5),
                                        rng=random.Random(0))
        self.assertEqual(len(bounded.activations), 5)

    def test_original_trace_is_never_mutated(self) -> None:
        original_count = len(self.trace.activations)
        apply_capture_policy(self.trace, CapturePolicy(max_buffer=1), rng=random.Random(0))
        self.assertEqual(len(self.trace.activations), original_count)


class Sampling(unittest.TestCase):
    def test_sample_rate_zero_drops_everything(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        trace = ActivationRecorder(rt, tenant="t").record([1, 2], ("mlp_post",))
        bounded = apply_capture_policy(trace, CapturePolicy(sample_rate=0.0), rng=random.Random(0))
        self.assertEqual(bounded.activations, [])

    def test_sample_rate_one_keeps_everything(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        trace = ActivationRecorder(rt, tenant="t").record([1, 2], ("mlp_post",))
        bounded = apply_capture_policy(trace, CapturePolicy(sample_rate=1.0), rng=random.Random(0))
        self.assertEqual(len(bounded.activations), len(trace.activations))


class TopKRetention(unittest.TestCase):
    def test_top_k_keeps_the_largest_magnitude_activations(self) -> None:
        trace_activations = [
            {"hook_point": "mlp_post", "layer": i, "shape": [1], "token_span": [0, 1],
             "values": [float(i)]}
            for i in range(5)
        ]
        from memory_fabric_neural.capture.schema import SCHEMA_ID, ExecutionTrace
        trace = ExecutionTrace(schema_id=SCHEMA_ID, execution_id="x", tenant="t",
                                model_digest="d", tokens=[1], hook_points=("mlp_post",),
                                activations=trace_activations)
        bounded = apply_capture_policy(trace, CapturePolicy(top_k_by_magnitude=2),
                                        rng=random.Random(0))
        kept_layers = sorted(a["layer"] for a in bounded.activations)
        self.assertEqual(kept_layers, [3, 4])  # the two largest magnitudes (3.0, 4.0)


class PrecisionPolicy(unittest.TestCase):
    def test_truncated_precision_rounds_values(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        trace = ActivationRecorder(rt, tenant="t").record([1], ("mlp_post",))
        bounded = apply_capture_policy(trace, CapturePolicy(precision="truncated"),
                                        rng=random.Random(0))
        for a in bounded.activations:
            for v in a["values"]:
                self.assertEqual(v, round(v, 4))

    def test_full_precision_leaves_values_unchanged(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        trace = ActivationRecorder(rt, tenant="t").record([1], ("mlp_post",))
        bounded = apply_capture_policy(trace, CapturePolicy(precision="full"), rng=random.Random(0))
        self.assertEqual([a["values"] for a in bounded.activations],
                          [a["values"] for a in trace.activations])


if __name__ == "__main__":
    unittest.main()
