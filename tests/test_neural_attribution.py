"""NMO Phase III P0: attribution engine (checklist 5.1), validated on synthetic ground truth --
a scoring function with known, additive per-memory contributions -- before any claim about a
real local-model trace (which is NOT_STARTED; see research/checklist/nmo-ledger.json)."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.capture.schema import SCHEMA_ID, ExecutionTrace
from memory_fabric_neural.provenance.attribution import (
    ANALYSIS_SCHEMA_ID,
    AnalysisRecord,
    BaselineComparison,
    activation_frequency_baseline,
    bootstrap_effect_ci,
    memory_removal_effects,
    memory_substitution_effects,
    random_baseline,
    rank_candidates,
)


def _additive_score(contributions: dict[str, float]):
    def score(memory_set: frozenset) -> float:
        return sum(contributions.get(m, 0.0) for m in memory_set)
    return score


class RemovalEffectsMatchKnownContributions(unittest.TestCase):
    def test_each_memorys_effect_equals_its_planted_contribution(self) -> None:
        contributions = {"m1": 3.0, "m2": -1.0, "m3": 0.0}
        score = _additive_score(contributions)
        effects = {e.memory_id: e.effect for e in memory_removal_effects(score, frozenset(contributions))}
        self.assertAlmostEqual(effects["m1"], 3.0)
        self.assertAlmostEqual(effects["m2"], -1.0)
        self.assertAlmostEqual(effects["m3"], 0.0)


class MatchedSubstitutionEffects(unittest.TestCase):
    """checklist 5.1 (NMO-088): 'matched substitution experiments.' Unlike removal, the memory
    slot stays occupied -- isolating whether this memory's content mattered from whether the
    slot being occupied at all mattered."""

    def test_substituting_with_a_zero_contribution_memory_equals_the_removal_effect(self) -> None:
        contributions = {"m1": 3.0, "m2": -1.0, "sub": 0.0}
        score = _additive_score(contributions)
        memory_set = frozenset({"m1", "m2"})
        sub_effects = {e.memory_id: e.effect for e in
                       memory_substitution_effects(score, memory_set, {"m1": "sub"})}
        removal_effects = {e.memory_id: e.effect for e in memory_removal_effects(score, memory_set)}
        self.assertAlmostEqual(sub_effects["m1"], removal_effects["m1"])

    def test_substituting_with_a_nonzero_contribution_memory_differs_from_removal(self) -> None:
        contributions = {"m1": 3.0, "m2": -1.0, "sub": 1.0}
        score = _additive_score(contributions)
        memory_set = frozenset({"m1", "m2"})
        effect = memory_substitution_effects(score, memory_set, {"m1": "sub"})[0]
        self.assertAlmostEqual(effect.effect, 2.0)  # 3.0 (m1) - 1.0 (sub), not 3.0 (pure removal)

    def test_a_substitute_for_a_memory_not_in_the_set_is_rejected(self) -> None:
        score = _additive_score({"m1": 1.0})
        with self.assertRaises(ValueError):
            memory_substitution_effects(score, frozenset({"m1"}), {"not-present": "sub"})


class RankingAndAbstention(unittest.TestCase):
    def test_candidates_are_ranked_by_effect_magnitude(self) -> None:
        contributions = {"big": 5.0, "small": 0.5, "negative": -4.0}
        score = _additive_score(contributions)
        effects = memory_removal_effects(score, frozenset(contributions))
        ranked = rank_candidates(effects, cis={e.memory_id: (e.effect, e.effect) for e in effects})
        self.assertEqual([c.memory_id for c in ranked], ["big", "negative", "small"])

    def test_a_zero_effect_memory_abstains_as_weak(self) -> None:
        contributions = {"irrelevant": 0.0, "real": 2.0}
        score = _additive_score(contributions)
        effects = memory_removal_effects(score, frozenset(contributions))
        ranked = {c.memory_id: c for c in rank_candidates(
            effects, cis={e.memory_id: (e.effect, e.effect) for e in effects})}
        self.assertTrue(ranked["irrelevant"].abstain)
        self.assertIn("weak", ranked["irrelevant"].abstain_reason)
        self.assertFalse(ranked["real"].abstain)

    def test_a_confidence_interval_straddling_zero_abstains_as_ambiguous(self) -> None:
        contributions = {"m1": 1.0}
        score = _additive_score(contributions)
        effects = memory_removal_effects(score, frozenset(contributions))
        ranked = rank_candidates(effects, cis={"m1": (-0.5, 0.5)})
        self.assertTrue(ranked[0].abstain)
        self.assertIn("straddles zero", ranked[0].abstain_reason)


class BootstrapUncertainty(unittest.TestCase):
    def test_a_stable_contribution_has_a_tight_interval_under_irrelevant_context_noise(self) -> None:
        contributions = {"m1": 2.0, "unrelated_a": 0.0, "unrelated_b": 0.0}
        score = _additive_score(contributions)
        rng = random.Random(0)

        def noise_fn(r: random.Random) -> frozenset:
            # context always includes the two unrelated, zero-effect memories; m1 is added by
            # the caller in bootstrap_effect_ci -- this should never move D_j since they're zero.
            return frozenset({"unrelated_a", "unrelated_b"})

        lo, hi = bootstrap_effect_ci(score, "m1", frozenset(contributions), rng, noise_fn=noise_fn)
        self.assertAlmostEqual(lo, 2.0, places=6)
        self.assertAlmostEqual(hi, 2.0, places=6)

    def test_without_noise_fn_the_interval_is_a_degenerate_point(self) -> None:
        contributions = {"m1": 1.5}
        score = _additive_score(contributions)
        lo, hi = bootstrap_effect_ci(score, "m1", frozenset(contributions), random.Random(0))
        self.assertEqual(lo, hi)
        self.assertAlmostEqual(lo, 1.5)


class BaselineAgreement(unittest.TestCase):
    def test_identical_rankings_score_perfect_agreement(self) -> None:
        comp = BaselineComparison(candidate_effects={"a": 3.0, "b": 1.0, "c": -2.0},
                                   baseline_effects={"a": 30.0, "b": 10.0, "c": -20.0})
        self.assertEqual(comp.agreement(), 1.0)

    def test_fully_reversed_rankings_score_zero_agreement(self) -> None:
        comp = BaselineComparison(candidate_effects={"a": 3.0, "b": 1.0, "c": -2.0},
                                   baseline_effects={"a": -3.0, "b": -1.0, "c": 2.0})
        self.assertEqual(comp.agreement(), 0.0)

    def test_random_baseline_rarely_agrees_perfectly_with_a_strong_real_signal(self) -> None:
        contributions = {"a": 10.0, "b": 5.0, "c": -8.0, "d": 2.0, "e": -1.0}
        score = _additive_score(contributions)
        real = {e.memory_id: e.effect for e in memory_removal_effects(score, frozenset(contributions))}
        agreements = []
        for seed in range(20):
            baseline = random_baseline(frozenset(contributions), random.Random(seed))
            agreements.append(BaselineComparison(real, baseline).agreement())
        # across 20 random baselines, the mean agreement with a real signal should hover near
        # chance (0.5), not consistently near 1.0 -- otherwise the comparison itself is broken.
        self.assertLess(sum(agreements) / len(agreements), 0.8)


def _trace_with_memory_inputs(memory_input_ids: tuple[str, ...]) -> ExecutionTrace:
    return ExecutionTrace(schema_id=SCHEMA_ID, execution_id="e", tenant="t", model_digest="d",
                           tokens=[0], hook_points=(), memory_input_ids=memory_input_ids)


class ActivationFrequencyBaseline(unittest.TestCase):
    """checklist 5.1 (NMO-094): 'activation frequency ... baselines.' A naive 'used more often
    must matter more' baseline, counted from real trace data (memory_input_ids), that a real
    attribution method must beat to demonstrate it measures something beyond usage counting."""

    def test_counts_equal_the_number_of_traces_each_memory_appears_in(self) -> None:
        traces = [
            _trace_with_memory_inputs(("m1", "m2")),
            _trace_with_memory_inputs(("m1",)),
            _trace_with_memory_inputs(("m2", "m3")),
        ]
        baseline = activation_frequency_baseline(traces)
        self.assertEqual(baseline, {"m1": 2.0, "m2": 2.0, "m3": 1.0})

    def test_a_memory_never_used_is_absent_not_zero(self) -> None:
        baseline = activation_frequency_baseline([_trace_with_memory_inputs(("m1",))])
        self.assertNotIn("unused", baseline)

    def test_no_traces_gives_an_empty_baseline(self) -> None:
        self.assertEqual(activation_frequency_baseline([]), {})

    def test_frequent_but_causally_irrelevant_memory_disagrees_with_a_real_signal(self) -> None:
        contributions = {"rare_but_causal": 10.0, "frequent_but_inert": 0.0}
        score = _additive_score(contributions)
        real = {e.memory_id: e.effect
                for e in memory_removal_effects(score, frozenset(contributions))}
        traces = [_trace_with_memory_inputs(("frequent_but_inert",)) for _ in range(5)]
        traces.append(_trace_with_memory_inputs(("rare_but_causal",)))
        baseline = activation_frequency_baseline(traces)
        # the baseline ranks the frequent-but-inert memory above the rare-but-causal one;
        # the real signal ranks the opposite way -- they disagree.
        self.assertGreater(baseline["frequent_but_inert"], baseline["rare_but_causal"])
        self.assertLess(real["frequent_but_inert"], real["rare_but_causal"])
        self.assertEqual(BaselineComparison(real, baseline).agreement(), 0.0)


class AnalysisRecordSchema(unittest.TestCase):
    """checklist 3.3: 'version execution, trace, component, intervention and analysis
    schemas' -- the analysis piece."""

    def test_a_removal_effect_wraps_into_a_versioned_record(self) -> None:
        contributions = {"m1": 3.0, "m2": -1.0}
        score = _additive_score(contributions)
        effect = memory_removal_effects(score, frozenset(contributions))[0]
        record = AnalysisRecord.from_removal_effect(effect)
        self.assertEqual(record.schema_id, ANALYSIS_SCHEMA_ID)
        self.assertEqual(record.kind, "removal")
        self.assertEqual(record.payload["memory_id"], effect.memory_id)

    def test_a_baseline_comparison_wraps_into_a_versioned_record_with_its_agreement(self) -> None:
        comparison = BaselineComparison({"m1": 1.0, "m2": 2.0}, {"m1": 1.0, "m2": 2.0})
        record = AnalysisRecord.from_baseline_comparison(comparison)
        self.assertEqual(record.kind, "baseline_comparison")
        self.assertAlmostEqual(record.payload["agreement"], 1.0)

    def test_an_unknown_kind_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            AnalysisRecord(kind="not_a_real_kind", payload={})

    def test_the_payload_is_plain_dicts_so_it_serializes_with_the_standard_library_alone(
        self,
    ) -> None:
        import json

        contributions = {"m1": 3.0}
        score = _additive_score(contributions)
        effect = memory_removal_effects(score, frozenset(contributions))[0]
        record = AnalysisRecord.from_removal_effect(effect)
        json.dumps(record.payload)  # no raise


if __name__ == "__main__":
    unittest.main()
