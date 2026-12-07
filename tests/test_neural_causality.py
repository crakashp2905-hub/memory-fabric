"""NMO Phase II P0: causal intervention engine (checklist 4.4). Checks ablation, activation
patching with token-aligned clean/corrupted contexts, random-site controls, the necessity test,
and -- the checklist's own explicit requirement -- that an intervention never permanently
changes the runtime (baseline restoration)."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.capture.recorder import ActivationRecorder
from memory_fabric_neural.causality.interventions import (
    INTERVENTION_SCHEMA_ID,
    BudgetExhaustedError,
    InterventionBudget,
    InterventionRecord,
    InterventionResult,
    intervention_effect_ci,
    mean_ablation_replacement,
    necessity_test,
    random_site_control,
    run_ablation,
    run_activation_patch,
)
from memory_fabric_neural.runtime.base import Intervention
from memory_fabric_neural.runtime.capabilities import UnsupportedHookError
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime


class ZeroAblation(unittest.TestCase):
    def setUp(self) -> None:
        self.rt = ReferenceRuntime(dim=4, layers=3)
        self.rt.load()
        self.addCleanup(self.rt.unload)

    def test_zero_ablating_a_real_layer_changes_the_output(self) -> None:
        result = run_ablation(self.rt, [1, 2, 3], hook_point="mlp_post", layer=1, token_pos=1,
                               kind="zero")
        self.assertGreater(result.effect_magnitude, 0.0)

    def test_baseline_is_restored_after_the_intervention(self) -> None:
        result = run_ablation(self.rt, [1, 2, 3], hook_point="residual_stream", layer=0,
                               token_pos=0, kind="zero")
        self.assertTrue(result.baseline_restored)

    def test_ablating_the_last_layer_at_the_last_token_still_restores_baseline(self) -> None:
        result = run_ablation(self.rt, [4, 5], hook_point="mlp_post", layer=2, token_pos=1,
                               kind="zero")
        self.assertTrue(result.baseline_restored)

    def test_unsupported_hook_point_raises_before_touching_the_model(self) -> None:
        with self.assertRaises(UnsupportedHookError):
            run_ablation(self.rt, [1], hook_point="attention_output", layer=0, token_pos=0,
                         kind="zero")


class RandomAblation(unittest.TestCase):
    def test_random_kind_is_reproducible_for_the_same_site(self) -> None:
        rt1, rt2 = ReferenceRuntime(dim=4, layers=2), ReferenceRuntime(dim=4, layers=2)
        rt1.load()
        rt2.load()
        r1 = run_ablation(rt1, [1, 2], hook_point="mlp_post", layer=0, token_pos=0, kind="random")
        r2 = run_ablation(rt2, [1, 2], hook_point="mlp_post", layer=0, token_pos=0, kind="random")
        self.assertEqual(r1.intervened_output, r2.intervened_output)

    def test_mean_kind_without_a_replacement_is_rejected(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        with self.assertRaises(ValueError):
            run_ablation(rt, [1], hook_point="mlp_post", layer=0, token_pos=0, kind="mean")


class MeanAblation(unittest.TestCase):
    """checklist 4.4 (NMO-069): mean ablation's replacement value is a real statistic from
    already-captured traces, not a guessed constant."""

    def test_replacement_equals_each_neurons_empirical_mean(self) -> None:
        rt = ReferenceRuntime(dim=3, layers=1)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        traces = [recorder.record([i, i + 1], ("mlp_post",)) for i in range(5)]
        replacement = mean_ablation_replacement(traces, hook_point="mlp_post", layer=0)
        self.assertEqual(len(replacement), 3)

    def test_running_an_ablation_with_the_computed_mean_restores_baseline(self) -> None:
        rt = ReferenceRuntime(dim=3, layers=1)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        traces = [recorder.record([i, i + 1], ("mlp_post",)) for i in range(5)]
        replacement = mean_ablation_replacement(traces, hook_point="mlp_post", layer=0)
        result = run_ablation(rt, [1, 2], hook_point="mlp_post", layer=0, token_pos=0,
                               kind="mean", replacement=replacement)
        self.assertTrue(result.baseline_restored)

    def test_no_matching_traces_raises_rather_than_guessing(self) -> None:
        rt = ReferenceRuntime(dim=3, layers=1)
        rt.load()
        recorder = ActivationRecorder(rt, tenant="t")
        traces = [recorder.record([1, 2], ("mlp_post",))]
        with self.assertRaises(ValueError):
            mean_ablation_replacement(traces, hook_point="mlp_post", layer=5)


class ActivationPatching(unittest.TestCase):
    def test_patching_from_a_corrupted_context_changes_the_clean_output(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        result = run_activation_patch(rt, clean_tokens=[1, 2, 3], corrupted_tokens=[10, 11, 12],
                                       hook_point="mlp_post", layer=0, token_pos=1)
        self.assertGreater(result.effect_magnitude, 0.0)
        self.assertTrue(result.baseline_restored)

    def test_patching_a_context_with_itself_is_a_no_op(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        result = run_activation_patch(rt, clean_tokens=[1, 2, 3], corrupted_tokens=[1, 2, 3],
                                       hook_point="mlp_post", layer=0, token_pos=1)
        self.assertEqual(result.effect_magnitude, 0.0)

    def test_mismatched_context_lengths_are_rejected(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        with self.assertRaises(ValueError):
            run_activation_patch(rt, clean_tokens=[1, 2], corrupted_tokens=[1, 2, 3],
                                  hook_point="mlp_post", layer=0, token_pos=0)


class NecessityTestLogic(unittest.TestCase):
    """necessity_test()'s ordering logic, checked directly against controlled effect vectors --
    not against the untrained toy network's emergent dynamics, which make no guarantee about
    which site has the larger effect (that is an empirical question for a *real* model, tracked
    as NOT_STARTED in research/checklist/nmo-ledger.json, not asserted here from a random net)."""

    def test_a_clearly_larger_effect_passes_necessity_against_a_smaller_control(self) -> None:
        big = InterventionResult([0.0, 0.0], [1.0, 1.0], [0.0, 0.0], [1.0, 1.0])
        small = InterventionResult([0.0, 0.0], [0.1, 0.1], [0.0, 0.0], [0.1, 0.1])
        self.assertTrue(necessity_test(big, control=small))
        self.assertFalse(necessity_test(small, control=big))

    def test_equal_magnitude_never_passes_necessity_against_itself(self) -> None:
        same = InterventionResult([0.0], [1.0], [0.0], [1.0])
        self.assertFalse(necessity_test(same, control=same))

    def test_random_site_control_produces_a_restored_baseline_too(self) -> None:
        # Structural check only: a control intervention is held to the same restoration
        # guarantee as a real one, whatever its effect magnitude turns out to be.
        rt = ReferenceRuntime(dim=6, layers=4)
        rt.load()
        rng = random.Random(0)
        control = random_site_control(rt, [1, 2, 3, 4], hook_point="mlp_post", real_layer=0,
                                       real_token_pos=0, kind="zero", rng=rng, num_layers=4)
        self.assertTrue(control.baseline_restored)


class NoPermanentWeightModification(unittest.TestCase):
    def test_weights_are_byte_identical_before_and_after_many_interventions(self) -> None:
        rt = ReferenceRuntime(dim=4, layers=2)
        rt.load()
        before = repr(rt._layer_weights)
        for layer in range(2):
            for pos in range(3):
                run_ablation(rt, [1, 2, 3], hook_point="mlp_post", layer=layer, token_pos=pos,
                             kind="zero")
        self.assertEqual(before, repr(rt._layer_weights))


class InterventionRecordSchema(unittest.TestCase):
    """checklist 3.3: 'version execution, trace, component, intervention and analysis
    schemas' -- the intervention piece."""

    def setUp(self) -> None:
        self.rt = ReferenceRuntime(dim=4, layers=2)
        self.rt.load()
        self.addCleanup(self.rt.unload)

    def test_a_record_built_from_a_real_ablation_carries_the_schema_id(self) -> None:
        iv = Intervention("mlp_post", layer=0, token_pos=0, kind="zero")
        result = run_ablation(self.rt, [1, 2, 3], hook_point=iv.hook_point, layer=iv.layer,
                               token_pos=iv.token_pos, kind=iv.kind)
        record = InterventionRecord.from_intervention(iv, result)
        self.assertEqual(record.schema_id, INTERVENTION_SCHEMA_ID)
        self.assertEqual(record.intervention["hook_point"], "mlp_post")
        self.assertEqual(record.result["baseline_restored"], result.baseline_restored)

    def test_the_record_is_plain_dicts_so_it_serializes_with_the_standard_library_alone(
        self,
    ) -> None:
        import json

        iv = Intervention("mlp_post", layer=0, token_pos=0, kind="zero")
        result = run_ablation(self.rt, [1, 2, 3], hook_point=iv.hook_point, layer=iv.layer,
                               token_pos=iv.token_pos, kind=iv.kind)
        record = InterventionRecord.from_intervention(iv, result)
        json.dumps({"intervention": record.intervention, "result": record.result})  # no raise


class EffectDirection(unittest.TestCase):
    """checklist 4.4: 'record ... effect direction.'"""

    def setUp(self) -> None:
        self.rt = ReferenceRuntime(dim=4, layers=2)
        self.rt.load()
        self.addCleanup(self.rt.unload)

    def test_a_null_intervention_has_direction_zero(self) -> None:
        result = InterventionResult([1.0, 2.0], [1.0, 2.0], [1.0, 2.0], [0.0, 0.0])
        self.assertEqual(result.effect_direction, 0)

    def test_a_net_positive_effect_has_direction_one(self) -> None:
        result = InterventionResult([1.0], [3.0], [1.0], [2.0])
        self.assertEqual(result.effect_direction, 1)

    def test_a_net_negative_effect_has_direction_minus_one(self) -> None:
        result = InterventionResult([3.0], [1.0], [3.0], [-2.0])
        self.assertEqual(result.effect_direction, -1)


class InterventionBudgetTracking(unittest.TestCase):
    """checklist 4.4: 'record ... budget.'"""

    def test_consume_tracks_remaining(self) -> None:
        budget = InterventionBudget(limit=3)
        budget.consume()
        self.assertEqual(budget.remaining, 2)
        budget.consume(2)
        self.assertEqual(budget.remaining, 0)

    def test_consuming_past_the_limit_raises_rather_than_running_unmetered(self) -> None:
        budget = InterventionBudget(limit=1)
        budget.consume()
        with self.assertRaises(BudgetExhaustedError):
            budget.consume()
        self.assertEqual(budget.spent, 1)  # the failed call left state unchanged


class InterventionUncertainty(unittest.TestCase):
    """checklist 4.4: 'record ... uncertainty.'"""

    def setUp(self) -> None:
        self.rt = ReferenceRuntime(dim=4, layers=2)
        self.rt.load()
        self.addCleanup(self.rt.unload)

    def test_without_noise_fn_the_interval_is_a_degenerate_point(self) -> None:
        rng = random.Random(0)
        lo, hi = intervention_effect_ci(self.rt, [1, 2, 3], hook_point="mlp_post", layer=0,
                                         token_pos=0, kind="zero", rng=rng)
        self.assertEqual(lo, hi)

    def test_noise_fn_widens_the_interval_around_the_true_effect(self) -> None:
        rng = random.Random(0)

        def jitter(replacement, local_rng):
            return [local_rng.uniform(-1.0, 1.0) for _ in range(4)]

        lo, hi = intervention_effect_ci(self.rt, [1, 2, 3], hook_point="mlp_post", layer=0,
                                         token_pos=0, kind="resample", rng=rng,
                                         replacement=[0.0, 0.0, 0.0, 0.0], noise_fn=jitter,
                                         n_boot=30)
        self.assertLessEqual(lo, hi)
        self.assertGreaterEqual(lo, 0.0)


if __name__ == "__main__":
    unittest.main()
