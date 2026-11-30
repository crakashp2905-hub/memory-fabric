"""NMO Phase VII P0-adjacent (checklist 9.2): typed Python SDK facade over the already-tested
runtime/capture/causality/profiling/receipt primitives."""

from __future__ import annotations

import unittest

from memory_fabric_neural.causality.interventions import InterventionResult
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime
from memory_fabric_neural.sdk import NeuralSession, new_rng


class SessionLifecycle(unittest.TestCase):
    def test_open_loads_the_runtime(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        session = NeuralSession.open(rt, tenant="t")
        self.assertTrue(rt.is_loaded)
        session.close()
        self.assertFalse(rt.is_loaded)

    def test_context_manager_closes_on_exit(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        with NeuralSession.open(rt, tenant="t") as session:
            self.assertTrue(session.runtime.is_loaded)
        self.assertFalse(rt.is_loaded)


class Capture(unittest.TestCase):
    def test_capture_delegates_to_the_recorder_and_binds_tenant(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        with NeuralSession.open(rt, tenant="tenant-a") as session:
            trace = session.capture([1, 2], ("mlp_post",))
            self.assertEqual(trace.tenant, "tenant-a")

    def test_check_parity_matches_the_recorders_own_result(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        with NeuralSession.open(rt, tenant="t") as session:
            self.assertTrue(session.check_parity([1, 2], ("mlp_post",)))


class Profiling(unittest.TestCase):
    def test_profile_returns_neuron_stats_for_the_captured_traces(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        with NeuralSession.open(rt, tenant="t") as session:
            trace = session.capture([1, 2], ("mlp_post",))
            stats = session.profile([trace], hook_point="mlp_post", layer=0)
            self.assertTrue(stats)


class Interventions(unittest.TestCase):
    def test_ablate_returns_a_restored_intervention_result(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        with NeuralSession.open(rt, tenant="t") as session:
            result = session.ablate([1], hook_point="mlp_post", layer=0, token_pos=0, kind="zero")
            self.assertIsInstance(result, InterventionResult)
            self.assertTrue(result.baseline_restored)

    def test_patch_delegates_to_activation_patching(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        with NeuralSession.open(rt, tenant="t") as session:
            result = session.patch([1, 2], [3, 4], hook_point="mlp_post", layer=0, token_pos=0)
            self.assertTrue(result.baseline_restored)


class Receipts(unittest.TestCase):
    def test_receipt_always_carries_authority_none_and_the_session_tenant(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        with NeuralSession.open(rt, tenant="tenant-a") as session:
            receipt = session.receipt(claim="c", confidence=0.8, kind="attribution")
            self.assertEqual(receipt.authority, "none")
            self.assertEqual(receipt.tenant, "tenant-a")
            self.assertEqual(receipt.kind, "attribution")


class BlackBoxFallback(unittest.TestCase):
    def test_black_box_counterfactual_delegates_and_stays_tier_l1(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        with NeuralSession.open(rt, tenant="t") as session:
            cf = session.black_box_counterfactual(
                memory_id="m1", tokens_with=[1, 2, 3], tokens_without=[1]
            )
            self.assertEqual(cf.tier, "L1")
            self.assertEqual(cf.memory_id, "m1")


class RngHelper(unittest.TestCase):
    def test_new_rng_is_deterministic_for_the_same_seed(self) -> None:
        a, b = new_rng(0), new_rng(0)
        self.assertEqual(a.random(), b.random())


if __name__ == "__main__":
    unittest.main()
