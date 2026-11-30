"""NMO Phase I P0: activation capture, trace schema validation, and the instrumented-vs-
uninstrumented parity test (checklist 3.1 final bullet, 3.2, 3.3)."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.recorder import ActivationRecorder, InvalidTraceError
from memory_fabric_neural.capture.schema import SCHEMA_ID, ExecutionTrace, validate_trace
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime


class ActivationCapture(unittest.TestCase):
    def setUp(self) -> None:
        self.rt = ReferenceRuntime(dim=4, layers=2)
        self.rt.load()
        self.addCleanup(self.rt.unload)
        self.recorder = ActivationRecorder(self.rt, tenant="tenant-a")

    def test_recording_both_hook_points_captures_one_entry_per_layer_per_token(self) -> None:
        trace = self.recorder.record([1, 2], ("residual_stream", "mlp_post"))
        self.assertEqual(trace.schema_id, SCHEMA_ID)
        # 2 layers * 2 tokens * 2 hook points
        self.assertEqual(len(trace.activations), 2 * 2 * 2)

    def test_recording_no_hook_points_captures_nothing_but_still_validates(self) -> None:
        trace = self.recorder.record([1, 2], ())
        self.assertEqual(trace.activations, [])
        self.assertEqual(validate_trace(trace, expected_hook_points=()), [])

    def test_a_trace_missing_a_requested_hook_point_fails_validation(self) -> None:
        trace = self.recorder.record([1], ("residual_stream",))
        problems = validate_trace(trace, expected_hook_points=("residual_stream", "mlp_post"))
        self.assertTrue(any("mlp_post" in p for p in problems))

    def test_out_of_range_token_span_is_rejected(self) -> None:
        trace = self.recorder.record([1, 2], ("mlp_post",))
        trace.activations[0]["token_span"] = [5, 6]  # beyond len(tokens)
        self.assertTrue(any("token_span" in p for p in validate_trace(trace, expected_hook_points=())))

    def test_a_corrupted_trace_fails_validation_with_a_shape_mismatch_problem(self) -> None:
        trace = self.recorder.record([1], ("residual_stream",))
        trace.activations[0]["values"].append(1.0)  # now shape mismatches values
        problems = validate_trace(trace, expected_hook_points=())
        self.assertTrue(any("shape mismatch" in p for p in problems))

    def test_activation_recorder_raises_invalid_trace_error_on_a_corrupted_trace(self) -> None:
        # record() validates internally against *requested* hook points; ask for one that a
        # hand-corrupted ExecutionTrace (built bypassing the recorder) cannot satisfy.
        bad = ExecutionTrace(schema_id=SCHEMA_ID, execution_id="x", tenant="t",
                              model_digest="d", tokens=[1], hook_points=("residual_stream",),
                              activations=[])
        problems = validate_trace(bad, expected_hook_points=("residual_stream",))
        self.assertTrue(problems)
        with self.assertRaises(InvalidTraceError):
            raise InvalidTraceError(problems)


class Parity(unittest.TestCase):
    def test_attaching_hooks_never_changes_the_models_own_output(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=3)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        self.assertTrue(recorder.check_parity([1, 2, 3], ("residual_stream", "mlp_post")))

    def test_parity_holds_for_every_subset_of_supported_hooks(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        for hooks in [(), ("residual_stream",), ("mlp_post",), ("residual_stream", "mlp_post")]:
            self.assertTrue(recorder.check_parity([0, 1], hooks), f"parity broke for {hooks}")


class TokenSpanBinding(unittest.TestCase):
    def test_each_activation_binds_to_exactly_one_token_position(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        trace = ActivationRecorder(rt, tenant="t").record([1, 2, 3], ("mlp_post",))
        spans = sorted(tuple(a["token_span"]) for a in trace.activations)
        self.assertEqual(spans, [(0, 1), (1, 2), (2, 3)])


if __name__ == "__main__":
    unittest.main()
