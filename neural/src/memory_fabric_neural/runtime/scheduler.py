"""Resource-aware scheduler (checklist 7.4, P1): trigger policies and budget enforcement for
deciding *when* and *how much* mechanistic analysis to run. Generic systems engineering --
nothing here needs a real model, only a stream of events and a cost to spend against a budget."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from enum import Enum


class TriggerReason(Enum):
    EVENT = "event"
    CONTRADICTION = "contradiction"
    CORRECTION = "correction"
    UNCERTAINTY = "uncertainty"
    RANDOM_AUDIT = "random_audit"


@dataclass(frozen=True)
class AnalysisEvent:
    """One candidate occasion for deeper analysis. `contradiction`/`correction` flag the two
    checklist-named triggers that fire on a *kind* of event; `uncertainty` is a confidence score
    in [0, 1] (low confidence = high uncertainty)."""

    event_id: str
    contradiction: bool = False
    correction: bool = False
    uncertainty: float | None = None


@dataclass(frozen=True)
class TriggerDecision:
    event_id: str
    triggered: bool
    reason: TriggerReason | None


@dataclass
class TriggerPolicy:
    """checklist 7.4: 'event-triggered, contradiction-triggered, correction-triggered,
    uncertainty-triggered and random audit sampling.' Every event is checked against each
    trigger in a fixed, documented priority order, so two policies given the same event and the
    same rng state always produce the same decision (AGENTS.md determinism rule)."""

    uncertainty_threshold: float = 0.3  # trigger when uncertainty exceeds this
    random_audit_rate: float = 0.0  # fraction of otherwise-untriggered events sampled anyway
    always_trigger_on_event: bool = False

    def decide(self, event: AnalysisEvent, rng: random.Random) -> TriggerDecision:
        if event.contradiction:
            return TriggerDecision(event.event_id, True, TriggerReason.CONTRADICTION)
        if event.correction:
            return TriggerDecision(event.event_id, True, TriggerReason.CORRECTION)
        if event.uncertainty is not None and event.uncertainty >= self.uncertainty_threshold:
            return TriggerDecision(event.event_id, True, TriggerReason.UNCERTAINTY)
        if self.always_trigger_on_event:
            return TriggerDecision(event.event_id, True, TriggerReason.EVENT)
        if self.random_audit_rate > 0 and rng.random() < self.random_audit_rate:
            return TriggerDecision(event.event_id, True, TriggerReason.RANDOM_AUDIT)
        return TriggerDecision(event.event_id, False, None)


class BudgetExceededError(RuntimeError):
    pass


@dataclass
class ResourceBudget:
    """checklist 7.4: 'per-tenant quotas, compute/RAM/storage/intervention budgets, priority,
    backpressure, cancellation and bounded retry.' One budget per tenant; `spend` raises rather
    than silently overspending, which is what 'backpressure' means at this layer -- the caller
    decides what to do about a raised BudgetExceededError (queue, drop, retry bounded)."""

    tenant: str
    compute_quota: float
    ram_quota: float
    storage_quota: float
    intervention_quota: int
    _compute_spent: float = field(default=0.0, init=False)
    _ram_spent: float = field(default=0.0, init=False)
    _storage_spent: float = field(default=0.0, init=False)
    _interventions_spent: int = field(default=0, init=False)

    def spend(self, *, compute: float = 0.0, ram: float = 0.0, storage: float = 0.0,
              interventions: int = 0) -> None:
        if self._compute_spent + compute > self.compute_quota:
            raise BudgetExceededError(f"tenant {self.tenant!r} exceeded compute quota")
        if self._ram_spent + ram > self.ram_quota:
            raise BudgetExceededError(f"tenant {self.tenant!r} exceeded RAM quota")
        if self._storage_spent + storage > self.storage_quota:
            raise BudgetExceededError(f"tenant {self.tenant!r} exceeded storage quota")
        if self._interventions_spent + interventions > self.intervention_quota:
            raise BudgetExceededError(f"tenant {self.tenant!r} exceeded intervention quota")
        self._compute_spent += compute
        self._ram_spent += ram
        self._storage_spent += storage
        self._interventions_spent += interventions

    def remaining_compute(self) -> float:
        return self.compute_quota - self._compute_spent

    def reset(self) -> None:
        self._compute_spent = self._ram_spent = self._storage_spent = 0.0
        self._interventions_spent = 0


def bounded_retry(fn, *, max_attempts: int = 3, is_retryable=lambda exc: True):
    """checklist 7.4: 'bounded retry.' Retries `fn()` up to `max_attempts` times only for
    exceptions `is_retryable` approves; the last exception is re-raised once attempts are
    exhausted, never silently swallowed."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - intentionally generic; caller filters via is_retryable
            if not is_retryable(exc):
                raise
            last_exc = exc
    assert last_exc is not None
    raise last_exc
