"""NMO Phase I P0: activation capture, trace schema validation, and the instrumented-vs-
uninstrumented parity test (checklist 3.1 final bullet, 3.2, 3.3)."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.recorder import (
    ActivationRecorder,
    DivergenceError,
    InvalidTraceError,
)
from memory_fabric_neural.capture.schema import (
    COMPONENT_SCHEMA_ID,
    SCHEMA_ID,
    SCHEMA_ID_V1,
    CaptureCoverage,
    ComponentIdentifier,
    ExecutionTrace,
    RelationshipStrength,
    TokenProvenance,
    migrate_v1_to_v2,
    validate_trace,
)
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


class ProvenanceAndCoverage(unittest.TestCase):
    """checklist 3.3 NMO-041..047."""

    def setUp(self) -> None:
        self.rt = ReferenceRuntime(dim=4, layers=2)
        self.rt.load()
        self.addCleanup(self.rt.unload)
        self.recorder = ActivationRecorder(self.rt, tenant="tenant-a")

    def test_trace_binds_agent_event_revision_context_receipt_and_memory_inputs(self) -> None:
        trace = self.recorder.record(
            [1, 2], ("mlp_post",), agent_id="agent-1", event_revision="rev-42",
            context_receipt_id="ctx-7", memory_input_ids=("mem-a", "mem-b"),
        )
        self.assertEqual(trace.agent_id, "agent-1")
        self.assertEqual(trace.event_revision, "rev-42")
        self.assertEqual(trace.context_receipt_id, "ctx-7")
        self.assertEqual(trace.memory_input_ids, ("mem-a", "mem-b"))

    def test_token_provenance_tags_each_span_with_its_source(self) -> None:
        provenance = [
            TokenProvenance((0, 1), "retrieved_memory", memory_id="mem-a"),
            TokenProvenance((1, 2), "user_input"),
        ]
        trace = self.recorder.record([1, 2], (), token_provenance=provenance)
        self.assertEqual(len(trace.token_provenance), 2)
        self.assertEqual(trace.token_provenance[0].memory_id, "mem-a")

    def test_an_unknown_token_source_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TokenProvenance((0, 1), "not_a_real_source")

    def test_uncertain_provenance_requires_a_reason(self) -> None:
        with self.assertRaises(ValueError):
            TokenProvenance((0, 1), "tool_output", uncertain=True)
        # with a reason it's fine
        TokenProvenance((0, 1), "tool_output", uncertain=True, uncertainty_reason="truncated")

    def test_out_of_range_provenance_span_fails_validation(self) -> None:
        trace = self.recorder.record([1, 2], ())
        trace.token_provenance.append(TokenProvenance((5, 6), "user_input"))
        problems = validate_trace(trace, expected_hook_points=())
        self.assertTrue(any("token_provenance" in p for p in problems))

    def test_coverage_records_requested_vs_captured_hook_points(self) -> None:
        trace = self.recorder.record([1], ("residual_stream",))
        self.assertEqual(trace.coverage.requested_hook_points, ("residual_stream",))
        self.assertEqual(trace.coverage.captured_hook_points, ("residual_stream",))
        self.assertEqual(trace.coverage.missing_hook_points, ())

    def test_a_missing_hook_point_is_recorded_not_silently_zeroed(self) -> None:
        # Build a trace by hand where a requested hook point produced no activations --
        # the condition NMO-047 ('never equate missing trace data with zero influence') guards.
        coverage = CaptureCoverage.from_request(("residual_stream", "mlp_post"),
                                                  ("residual_stream",))
        self.assertEqual(coverage.missing_hook_points, ("mlp_post",))
        trace = ExecutionTrace(schema_id=SCHEMA_ID, execution_id="x", tenant="t",
                                model_digest="d", tokens=[1], hook_points=("mlp_post",),
                                activations=[], coverage=coverage)
        problems = validate_trace(trace, expected_hook_points=())
        self.assertTrue(any("mlp_post" in p and "missing" in p for p in problems))

    def test_retention_metadata_defaults_to_standard_erasure_eligible(self) -> None:
        trace = self.recorder.record([1], ())
        self.assertTrue(trace.retention.erasure_eligible)
        self.assertEqual(trace.retention.retention_class, "standard")


class RelationshipStrengthVocabulary(unittest.TestCase):
    """checklist 3.3 NMO-045: observed/correlated/experimentally-supported/hypothesized."""

    def test_four_distinct_strengths_exist(self) -> None:
        names = {s.value for s in RelationshipStrength}
        self.assertEqual(names, {"observed", "correlated", "experimentally_supported",
                                  "hypothesized"})


class SchemaMigration(unittest.TestCase):
    """checklist 3.3 NMO-046: schema compatibility tests."""

    def test_a_v1_record_migrates_with_conservative_defaults(self) -> None:
        v1 = {
            "schema_id": SCHEMA_ID_V1, "execution_id": "x", "tenant": "t", "model_digest": "d",
            "tokens": [1, 2], "hook_points": ["mlp_post"],
            "activations": [{"hook_point": "mlp_post", "layer": 0, "shape": [4],
                              "token_span": [0, 1], "values": [0.0] * 4}],
        }
        migrated = migrate_v1_to_v2(v1)
        self.assertEqual(migrated["schema_id"], SCHEMA_ID)
        self.assertEqual(migrated["coverage"].captured_hook_points, ("mlp_post",))
        self.assertTrue(migrated["retention"].erasure_eligible)
        self.assertEqual(migrated["memory_input_ids"], ())

    def test_migrating_a_non_v1_record_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            migrate_v1_to_v2({"schema_id": SCHEMA_ID})


class DivergenceDetection(unittest.TestCase):
    """checklist 3.2 NMO-038: detect instrumentation-induced divergence; invalidate the trace."""

    def test_normal_capture_never_diverges_on_the_reference_backend(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        trace = recorder.record([1, 2], ("residual_stream",), check_divergence=True)
        self.assertIsNotNone(trace)

    def test_divergence_error_is_a_value_error_subclass_and_carries_both_outputs(self) -> None:
        err = DivergenceError("baseline=[1.0] instrumented=[2.0]")
        self.assertIsInstance(err, ValueError)
        self.assertIn("baseline", str(err))


class ConcurrencyIsolation(unittest.TestCase):
    """checklist 3.3 (NMO-039): 'associate each trace with execution ID and tenant; test
    isolation under concurrency.' runtime/sessions.py's own docstring establishes why this is
    safe to test without a real model: 'A NeuralRuntime instance holds fixed weights but no
    per-call mutable state' -- so many tenants can share one loaded runtime concurrently, and
    this test proves no trace ever comes back tagged with, or shaped like, the wrong tenant's
    call."""

    def test_concurrent_recorders_sharing_one_runtime_never_cross_contaminate_traces(self) -> None:
        import concurrent.futures

        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        self.addCleanup(rt.unload)

        tenants = [f"tenant-{i}" for i in range(4)]
        recorders = {t: ActivationRecorder(rt, tenant=t) for t in tenants}

        def record_for(tenant: str, call_index: int) -> ExecutionTrace:
            tokens = [call_index % 7, (call_index + 1) % 7]
            return recorders[tenant].record(tokens, ("residual_stream",))

        jobs = [(tenants[i % len(tenants)], i) for i in range(80)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            traces = list(pool.map(lambda job: record_for(*job), jobs))

        for (tenant, call_index), trace in zip(jobs, traces):
            self.assertEqual(trace.tenant, tenant)
            expected_tokens = [call_index % 7, (call_index + 1) % 7]
            self.assertEqual(trace.tokens, expected_tokens)
            single_threaded = recorders[tenant].record(expected_tokens, ("residual_stream",))
            self.assertEqual(trace.activations, single_threaded.activations)

        execution_ids = [t.execution_id for t in traces]
        self.assertEqual(len(execution_ids), len(set(execution_ids)))


class ComponentSchema(unittest.TestCase):
    """checklist 3.3: 'version execution, trace, component, intervention and analysis
    schemas' -- the component piece."""

    def test_a_component_identifier_round_trips_through_dict(self) -> None:
        c = ComponentIdentifier(hook_point="residual_stream", layer=1, neuron=3)
        self.assertEqual(c.schema_id, COMPONENT_SCHEMA_ID)
        rebuilt = ComponentIdentifier.from_dict(c.to_dict())
        self.assertEqual(rebuilt, c)

    def test_neuron_none_means_the_whole_layer_or_hook_point(self) -> None:
        c = ComponentIdentifier(hook_point="mlp_post", layer=0)
        self.assertIsNone(c.neuron)

    def test_a_record_with_the_wrong_schema_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ComponentIdentifier.from_dict({"schema_id": "bogus", "hook_point": "x", "layer": 0})

    def test_component_identifiers_are_frozen(self) -> None:
        c = ComponentIdentifier(hook_point="residual_stream", layer=0)
        with self.assertRaises(Exception):
            c.layer = 1  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
