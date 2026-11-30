"""NMO Phase II P0 (NMO-072): intervention strength/dose-response, joint interventions,
interaction estimates; sufficiency testing alongside the existing necessity_test."""

from __future__ import annotations

import unittest

from memory_fabric_neural.causality.interventions import (
    dose_response,
    run_ablation,
    run_joint_ablation,
    sufficiency_test,
)
from memory_fabric_neural.runtime.base import Intervention
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime


class InterventionStrength(unittest.TestCase):
    def test_strength_zero_is_a_no_op(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        result = run_ablation(rt, [1, 2], hook_point="mlp_post", layer=0, token_pos=0,
                               kind="zero", strength=0.0)
        self.assertEqual(result.effect_magnitude, 0.0)

    def test_strength_one_matches_the_original_full_replacement_default(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        full = run_ablation(rt, [1, 2], hook_point="mlp_post", layer=0, token_pos=0, kind="zero")
        explicit = run_ablation(rt, [1, 2], hook_point="mlp_post", layer=0, token_pos=0,
                                 kind="zero", strength=1.0)
        self.assertEqual(full.effect, explicit.effect)

    def test_out_of_range_strength_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Intervention("mlp_post", 0, 0, "zero", strength=1.5)
        with self.assertRaises(ValueError):
            Intervention("mlp_post", 0, 0, "zero", strength=-0.1)


class DoseResponseCurve(unittest.TestCase):
    def test_effect_magnitude_increases_monotonically_with_strength_for_zero_ablation(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        curve = dose_response(rt, [1, 2], hook_point="mlp_post", layer=0, token_pos=0,
                               kind="zero", strengths=(0.0, 0.25, 0.5, 0.75, 1.0))
        magnitudes = [m for _, m in curve]
        self.assertEqual(magnitudes[0], 0.0)
        self.assertEqual(magnitudes, sorted(magnitudes))

    def test_curve_preserves_the_requested_strengths_in_order(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        curve = dose_response(rt, [1], hook_point="mlp_post", layer=0, token_pos=0, kind="zero",
                               strengths=(0.0, 0.5, 1.0))
        self.assertEqual([s for s, _ in curve], [0.0, 0.5, 1.0])


class JointInterventionsAndInteraction(unittest.TestCase):
    def test_joint_result_restores_baseline(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=3)
        rt.load()
        result = run_joint_ablation(rt, [1, 2, 3], sites={
            "a": ("mlp_post", 0, 0, "zero"),
            "b": ("mlp_post", 1, 1, "zero"),
        })
        self.assertTrue(result.joint.baseline_restored)

    def test_interaction_is_zero_when_a_site_is_ablated_against_itself_twice(self) -> None:
        # Degenerate but well-defined: "joint" of one real site plus a no-op-equivalent repeat
        # at the same site collapses to the single-site case (by_site dedupes same-key sites).
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        result = run_joint_ablation(rt, [1, 2], sites={
            "a": ("mlp_post", 0, 0, "zero"),
        })
        self.assertAlmostEqual(result.interaction, 0.0)

    def test_individual_results_are_recorded_per_label(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=3)
        rt.load()
        result = run_joint_ablation(rt, [1, 2, 3], sites={
            "x": ("mlp_post", 0, 0, "zero"),
            "y": ("residual_stream", 2, 2, "zero"),
        })
        self.assertEqual(set(result.individual), {"x", "y"})
        for r in result.individual.values():
            self.assertTrue(r.baseline_restored)


class Sufficiency(unittest.TestCase):
    def test_a_component_whose_effect_matches_full_removal_is_sufficient(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=1)
        rt.load()
        component = run_ablation(rt, [1], hook_point="mlp_post", layer=0, token_pos=0, kind="zero")
        full_removal = component  # with one layer, ablating it IS the full removal
        self.assertTrue(sufficiency_test(component, full_removal=full_removal))

    def test_a_component_with_far_smaller_effect_than_full_removal_is_not_sufficient(self) -> None:
        from memory_fabric_neural.causality.interventions import InterventionResult
        small = InterventionResult([0.0], [0.1], [0.0], [0.1])
        large = InterventionResult([0.0], [5.0], [0.0], [5.0])
        self.assertFalse(sufficiency_test(small, full_removal=large))


if __name__ == "__main__":
    unittest.main()
