"""NMO Phase V P1 (checklist 7.2): multi-agent mechanistic analysis -- shared-memory tracing
across agents, unsupported-amplification detection, and common-mode error rate."""

from __future__ import annotations

import unittest

from memory_fabric_neural.provenance.multi_agent import (
    AgentInterpretation,
    common_mode_error_rate,
    detect_unsupported_amplification,
    trace_shared_memory,
)


def _additive(contributions: dict[str, float]):
    def score(memory_set: frozenset) -> float:
        return sum(contributions.get(m, 0.0) for m in memory_set)
    return score


class SharedMemoryTracing(unittest.TestCase):
    def test_each_agent_gets_its_own_interpretation_of_the_same_memory(self) -> None:
        agents = {
            "agent-a": _additive({"m1": 3.0}),
            "agent-b": _additive({"m1": 5.0}),
        }
        results = trace_shared_memory(agents, "m1", frozenset({"m1"}))
        by_agent = {r.agent_id: r.effect for r in results}
        self.assertEqual(by_agent["agent-a"], 3.0)
        self.assertEqual(by_agent["agent-b"], 5.0)


class UnsupportedAmplification(unittest.TestCase):
    def test_full_agreement_matching_an_independent_baseline_is_not_amplification(self) -> None:
        interpretations = [AgentInterpretation("a", "m1", 3.0),
                            AgentInterpretation("b", "m1", 3.0)]
        verdict = detect_unsupported_amplification(interpretations, independent_baseline_effect=3.0)
        self.assertEqual(verdict.agent_agreement, 1.0)
        self.assertFalse(verdict.amplification_suspected)

    def test_full_agreement_far_from_an_independent_baseline_is_amplification(self) -> None:
        interpretations = [AgentInterpretation("a", "m1", 10.0),
                            AgentInterpretation("b", "m1", 10.0),
                            AgentInterpretation("c", "m1", 10.0)]
        verdict = detect_unsupported_amplification(interpretations, independent_baseline_effect=1.0)
        self.assertTrue(verdict.amplification_suspected)

    def test_disagreeing_agents_are_not_flagged_as_amplification(self) -> None:
        interpretations = [AgentInterpretation("a", "m1", 10.0),
                            AgentInterpretation("b", "m1", -10.0)]
        verdict = detect_unsupported_amplification(interpretations, independent_baseline_effect=1.0)
        self.assertLess(verdict.agent_agreement, 0.9)
        self.assertFalse(verdict.amplification_suspected)

    def test_no_baseline_means_no_amplification_claim_is_made(self) -> None:
        interpretations = [AgentInterpretation("a", "m1", 10.0),
                            AgentInterpretation("b", "m1", 10.0)]
        verdict = detect_unsupported_amplification(interpretations, independent_baseline_effect=None)
        self.assertFalse(verdict.amplification_suspected)

    def test_empty_interpretations_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            detect_unsupported_amplification([], independent_baseline_effect=0.0)


class CommonModeErrors(unittest.TestCase):
    def test_all_agents_erring_gives_rate_one(self) -> None:
        self.assertEqual(common_mode_error_rate({"a": True, "b": True}), 1.0)

    def test_no_agents_erring_gives_rate_zero(self) -> None:
        self.assertEqual(common_mode_error_rate({"a": False, "b": False}), 0.0)

    def test_empty_input_gives_rate_zero_not_a_crash(self) -> None:
        self.assertEqual(common_mode_error_rate({}), 0.0)


if __name__ == "__main__":
    unittest.main()
