"""Read-only decision proposals derived from a belief state."""

from __future__ import annotations

__stability__ = "experimental"

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

import memorygovfabric.decision_models as decision_models
from memorygovfabric.decision_models import DecisionContext, DecisionOption, DecisionProposal
from memorygovfabric_labs.causal_replay.state import BeliefState
from memorygovfabric_labs.causal_replay.types import NonReplayable, digest_json


@dataclass(frozen=True)
class ThresholdPolicy:
    variable: str
    investigate_above: float = 0.35
    diagnose_above: float = 0.85
    policy_id: str = "investigate-threshold-v1"

    @property
    def implementation_digest(self) -> str:
        """Digest the local policy and proposal contract sources plus parameters."""
        try:
            sources = {
                "policy.py": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                # decision_models lives in the core, which may be a different distribution
                # (memorygovfabric-labs depends on it); resolve its real file, not a relative guess.
                "decision_models.py": hashlib.sha256(
                    Path(decision_models.__file__).read_bytes()).hexdigest(),
            }
        except OSError as exc:
            raise NonReplayable("policy implementation source is unavailable") from exc
        return digest_json({"schema": "memory-fabric-cdm-v1",
            "implementation": "threshold-policy-source-digest-v1", "sources": sources,
            "policy_id": self.policy_id, "variable": self.variable,
            "investigate_above": self.investigate_above,
            "diagnose_above": self.diagnose_above})

    def __post_init__(self) -> None:
        if (type(self.variable) is not str or not self.variable
                or type(self.policy_id) is not str or not self.policy_id
                or type(self.investigate_above) not in (int, float)
                or type(self.diagnose_above) not in (int, float)
                or not math.isfinite(self.investigate_above)
                or not math.isfinite(self.diagnose_above)
                or not 0 <= self.investigate_above <= self.diagnose_above <= 1):
            raise ValueError("thresholds must be ordered within [0,1]")

    def propose(self, state: BeliefState) -> DecisionProposal:
        p = state.posterior[self.variable]
        options = (DecisionOption("monitor", "Continue monitoring"),
                   DecisionOption("investigate", "Gather more evidence"),
                   DecisionOption("diagnose", "Record a provisional diagnosis"))
        context = DecisionContext("simulated diagnostic decision", options,
                                  tuple(o.observation_id for o in state.observations))
        if p >= self.diagnose_above:
            scores = {"monitor": 0.05, "investigate": 0.15, "diagnose": 0.8}
        elif p >= self.investigate_above:
            scores = {"monitor": 0.1, "investigate": 0.8, "diagnose": 0.1}
        else:
            scores = {"monitor": 0.8, "investigate": 0.15, "diagnose": 0.05}
        total = sum(scores.values())
        probs = {k: v / total for k, v in scores.items()}
        selected = max(probs, key=lambda option: probs[option])
        return DecisionProposal(selected, probs, False, probs[selected],
                                context.evidence_ids, ("deterministic threshold policy",),
                                self.policy_id).validate(context)
