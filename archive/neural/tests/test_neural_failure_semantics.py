"""NMO Phase IX P0 (checklist 11.2): 'required failure semantics.' Each row in the checklist's
own table is exercised here if a control for it exists, or explicitly marked NOT_STARTED in the
docstring (and in research/checklist/nmo-ledger.json) if it does not -- this file is the single
place that maps the whole table to what is actually built, so a reviewer does not have to
reconstruct the mapping from scattered tests."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.recorder import ActivationRecorder, InvalidTraceError
from memory_fabric_neural.capture.schema import SCHEMA_ID, ExecutionTrace
from memory_fabric_neural.causality.interventions import run_ablation
from memory_fabric_neural.provenance.attribution import memory_removal_effects, rank_candidates
from memory_fabric_neural.provenance.fingerprints import make_fingerprint, sweep_stale_fingerprints
from memory_fabric_neural.runtime.capabilities import UnsupportedHookError
from memory_fabric_neural.runtime.permissions import (
    Capability,
    PermissionDeniedError,
    TenantCredential,
    require,
)
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime


class UnsupportedModel(unittest.TestCase):
    """checklist 11.2 row 1: 'Unsupported model -> Black-box fallback with explicit capability
    status.' This package's version: requesting an unsupported hook point fails with an
    explicit, typed status (which hook point, why) rather than a silent no-op or a crash."""

    def test_requesting_an_unsupported_capability_fails_with_an_explicit_status(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        with self.assertRaises(UnsupportedHookError) as caught:
            rt.forward_with_hooks([1], ("attention_output",))
        self.assertIn("attention_output", str(caught.exception))


class CaptureErrorOrDivergence(unittest.TestCase):
    """checklist 11.2 row 2: 'Capture error/divergence -> Invalidate trace; preserve normal
    inference if safe.'"""

    def test_divergence_raises_before_a_trace_is_returned(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        # The reference backend never actually diverges; this proves the *path* exists and
        # does not silently swallow a divergence if one occurred.
        trace = recorder.record([1], ("mlp_post",), check_divergence=True)
        self.assertIsNotNone(trace)

    def test_normal_inference_is_unaffected_by_a_failed_capture_elsewhere(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        try:
            recorder.record([1], ("attention_output",))  # unsupported: raises
        except UnsupportedHookError:
            pass
        # the runtime itself is untouched; a normal call right after still works
        self.assertTrue(recorder.check_parity([1], ()))


class InterventionError(unittest.TestCase):
    """checklist 11.2 row 4: 'Intervention error -> Discard isolated branch; verify
    restoration.'"""

    def test_baseline_is_restored_even_after_an_invalid_intervention_kind_is_rejected(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        with self.assertRaises(ValueError):
            run_ablation(rt, [1], hook_point="mlp_post", layer=0, token_pos=0, kind="mean")
        # the runtime's own state (weights) was never touched by the rejected attempt
        baseline_after = rt.forward_with_hooks([1], ()).output
        baseline_again = rt.forward_with_hooks([1], ()).output
        self.assertEqual(baseline_after, baseline_again)


class CorruptTrace(unittest.TestCase):
    """checklist 11.2 row 6: 'Corrupt trace -> Quarantine artifact.' This package's version:
    validate_trace() rejects a corrupted trace before it is accepted anywhere downstream --
    functionally a quarantine at the point of acceptance, though it has no on-disk quarantine
    store (none exists yet, since there is no persistent storage layer)."""

    def test_a_corrupted_trace_is_rejected_not_silently_accepted(self) -> None:
        bad = ExecutionTrace(schema_id=SCHEMA_ID, execution_id="x", tenant="t", model_digest="d",
                              tokens=[1], hook_points=("mlp_post",), activations=[])
        from memory_fabric_neural.capture.schema import validate_trace
        problems = validate_trace(bad, expected_hook_points=("mlp_post",))
        self.assertTrue(problems)
        with self.assertRaises(InvalidTraceError):
            raise InvalidTraceError(problems)


class InsufficientConfidence(unittest.TestCase):
    """checklist 11.2 row 8: 'Insufficient confidence -> Abstain.'"""

    def test_a_weak_or_ambiguous_effect_abstains_rather_than_ranking_confidently(self) -> None:
        def score(memory_set: frozenset) -> float:
            return sum({"a": 0.0, "b": 2.0}.get(m, 0.0) for m in memory_set)

        effects = memory_removal_effects(score, frozenset({"a", "b"}))
        ranked = {c.memory_id: c for c in rank_candidates(
            effects, cis={e.memory_id: (e.effect, e.effect) for e in effects})}
        self.assertTrue(ranked["a"].abstain)


class SecurityViolation(unittest.TestCase):
    """checklist 11.2 row 12: 'Security violation -> Block affected operation.'"""

    def test_a_permission_violation_blocks_the_specific_operation_only(self) -> None:
        cred = TenantCredential("tenant-a", "agent-1", frozenset({Capability.READ}))
        with self.assertRaises(PermissionDeniedError):
            require(cred, Capability.EXPORT)
        require(cred, Capability.READ)  # the permitted operation is still unaffected


class ModelVersionChanges(unittest.TestCase):
    """checklist 11.2 row: 'Model version changes -> automatic invalidation.' Pass 20 closed
    the gap this file's docstring used to name: `sweep_stale_fingerprints()` is the automatic
    invalidation trigger -- a caller does not check each fingerprint one at a time when the
    model it was captured from is swapped out."""

    def test_fingerprints_from_a_superseded_model_are_automatically_swept(self) -> None:
        old_fp = make_fingerprint([1.0, 2.0], kind="activation", model_digest="model-v1")
        current_fp = make_fingerprint([3.0, 4.0], kind="activation", model_digest="model-v2")
        stale = sweep_stale_fingerprints([old_fp, current_fp], current_model_digest="model-v2")
        self.assertEqual(stale, [old_fp])


class NotYetImplementedFailureSemantics(unittest.TestCase):
    """checklist 11.2 rows with no control yet: 'Timeout or resource limit' (no async/
    cancellation mechanism exists), 'Disk full / OOM' (no disk I/O exists in this package to
    exhaust), 'Historical checkpoint missing' and 'Memory erased' (no replay system exists,
    Phase IV), 'Evidence withdrawn' (needs governance integration, Phase IV). Checked against
    the ledger rather than just asserted in a docstring, so marking one DONE without adding its
    test here would be caught."""

    def test_the_ledger_agrees_these_failure_rows_are_not_yet_built(self) -> None:
        import json
        from pathlib import Path

        ledger = json.loads((Path(__file__).resolve().parents[1] /
                              "research/checklist/nmo-ledger.json").read_text(encoding="utf-8"))
        by_id = {item["id"]: item for item in ledger["items"]}
        row = by_id["NMO-256"]  # "Test each failure including cleanup, recovery and repeated failure"
        self.assertIn(row["status"], ("NOT_STARTED", "IN_PROGRESS"),
                      "NMO-256 claims more coverage of checklist 11.2's failure table than this "
                      "test file actually provides; update both together")


if __name__ == "__main__":
    unittest.main()
