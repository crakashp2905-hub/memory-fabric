"""NMO Phase V P1 (checklist 7.4): resource-aware scheduler -- trigger policies and budget
enforcement."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.runtime.scheduler import (
    AnalysisEvent,
    BudgetExceededError,
    ResourceBudget,
    TriggerPolicy,
    TriggerReason,
    bounded_retry,
)


class TriggerPriority(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = TriggerPolicy(uncertainty_threshold=0.5)
        self.rng = random.Random(0)

    def test_contradiction_always_triggers(self) -> None:
        event = AnalysisEvent("e1", contradiction=True)
        decision = self.policy.decide(event, self.rng)
        self.assertTrue(decision.triggered)
        self.assertEqual(decision.reason, TriggerReason.CONTRADICTION)

    def test_correction_triggers_when_not_a_contradiction(self) -> None:
        event = AnalysisEvent("e1", correction=True)
        decision = self.policy.decide(event, self.rng)
        self.assertEqual(decision.reason, TriggerReason.CORRECTION)

    def test_high_uncertainty_triggers(self) -> None:
        event = AnalysisEvent("e1", uncertainty=0.9)
        decision = self.policy.decide(event, self.rng)
        self.assertEqual(decision.reason, TriggerReason.UNCERTAINTY)

    def test_low_uncertainty_does_not_trigger(self) -> None:
        event = AnalysisEvent("e1", uncertainty=0.1)
        decision = self.policy.decide(event, self.rng)
        self.assertFalse(decision.triggered)

    def test_an_uneventful_event_does_not_trigger_by_default(self) -> None:
        event = AnalysisEvent("e1")
        decision = self.policy.decide(event, self.rng)
        self.assertFalse(decision.triggered)

    def test_random_audit_sampling_fires_at_the_configured_rate(self) -> None:
        policy = TriggerPolicy(random_audit_rate=1.0)
        event = AnalysisEvent("e1")
        decision = policy.decide(event, random.Random(0))
        self.assertEqual(decision.reason, TriggerReason.RANDOM_AUDIT)

    def test_contradiction_takes_priority_over_random_audit(self) -> None:
        policy = TriggerPolicy(random_audit_rate=1.0)
        event = AnalysisEvent("e1", contradiction=True)
        decision = policy.decide(event, random.Random(0))
        self.assertEqual(decision.reason, TriggerReason.CONTRADICTION)


class BudgetEnforcement(unittest.TestCase):
    def test_spending_within_quota_succeeds(self) -> None:
        budget = ResourceBudget("tenant-a", compute_quota=10.0, ram_quota=10.0,
                                 storage_quota=10.0, intervention_quota=5)
        budget.spend(compute=5.0, interventions=2)
        self.assertEqual(budget.remaining_compute(), 5.0)

    def test_exceeding_compute_quota_raises(self) -> None:
        budget = ResourceBudget("tenant-a", compute_quota=1.0, ram_quota=10.0,
                                 storage_quota=10.0, intervention_quota=5)
        with self.assertRaises(BudgetExceededError):
            budget.spend(compute=2.0)

    def test_exceeding_intervention_quota_raises(self) -> None:
        budget = ResourceBudget("tenant-a", compute_quota=10.0, ram_quota=10.0,
                                 storage_quota=10.0, intervention_quota=1)
        budget.spend(interventions=1)
        with self.assertRaises(BudgetExceededError):
            budget.spend(interventions=1)

    def test_a_failed_spend_does_not_partially_commit(self) -> None:
        budget = ResourceBudget("tenant-a", compute_quota=10.0, ram_quota=1.0,
                                 storage_quota=10.0, intervention_quota=5)
        with self.assertRaises(BudgetExceededError):
            budget.spend(compute=5.0, ram=5.0)  # ram exceeds; compute should not be committed
        self.assertEqual(budget.remaining_compute(), 10.0)

    def test_reset_clears_all_spending(self) -> None:
        budget = ResourceBudget("tenant-a", compute_quota=10.0, ram_quota=10.0,
                                 storage_quota=10.0, intervention_quota=5)
        budget.spend(compute=5.0)
        budget.reset()
        self.assertEqual(budget.remaining_compute(), 10.0)


class BoundedRetry(unittest.TestCase):
    def test_succeeds_on_a_later_attempt_within_the_bound(self) -> None:
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise ValueError("not yet")
            return "ok"

        self.assertEqual(bounded_retry(flaky, max_attempts=5), "ok")
        self.assertEqual(calls["n"], 3)

    def test_gives_up_after_max_attempts_and_reraises(self) -> None:
        def always_fails():
            raise ValueError("nope")

        with self.assertRaises(ValueError):
            bounded_retry(always_fails, max_attempts=3)

    def test_a_non_retryable_exception_is_raised_immediately(self) -> None:
        calls = {"n": 0}

        def fails_once():
            calls["n"] += 1
            raise KeyError("fatal")

        with self.assertRaises(KeyError):
            bounded_retry(fails_once, max_attempts=5,
                          is_retryable=lambda exc: isinstance(exc, ValueError))
        self.assertEqual(calls["n"], 1)


if __name__ == "__main__":
    unittest.main()
