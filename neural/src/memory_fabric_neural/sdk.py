"""Typed Python SDK (checklist 9.2): one ergonomic facade over the runtime, capture, causality,
profiling and attribution modules, so a caller does not have to assemble them by hand the way
every test file in this package currently does. Nothing here is new capability -- it is the
same already-tested functions and classes, wired together, with explicit typed parameters
rather than a `**kwargs` passthrough (a 'typed SDK' that loses types at its own boundary would
not be one)."""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass

from .capture.recorder import ActivationRecorder
from .capture.schema import ExecutionTrace, TokenProvenance
from .causality.interventions import InterventionResult, run_ablation, run_activation_patch
from .profiling.stats import NeuronStats, neuron_stats
from .provenance.receipts import SCHEMA_ID, MechanisticReceipt
from .runtime.base import NeuralRuntime
from .runtime.black_box import BlackBoxCounterfactual, run_black_box_counterfactual
from .runtime.capabilities import CapabilitySet


@dataclass
class NeuralSession:
    """checklist 9.2's 'typed Python SDK', built on top of §3-5's already-tested primitives."""

    runtime: NeuralRuntime
    tenant: str

    def __post_init__(self) -> None:
        self._recorder = ActivationRecorder(self.runtime, tenant=self.tenant)

    @classmethod
    def open(cls, runtime: NeuralRuntime, *, tenant: str) -> "NeuralSession":
        """Loads the runtime (idempotent) and returns a ready-to-use session."""
        runtime.load()
        return cls(runtime, tenant)

    def close(self) -> None:
        self.runtime.unload()

    def __enter__(self) -> "NeuralSession":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def capabilities(self) -> CapabilitySet:
        return self.runtime.capabilities()

    def capture(self, tokens: list[int], hook_points: tuple[str, ...], *,
                agent_id: str | None = None, event_revision: str | None = None,
                context_receipt_id: str | None = None, memory_input_ids: tuple[str, ...] = (),
                token_provenance: list[TokenProvenance] | None = None,
                check_divergence: bool = False) -> ExecutionTrace:
        return self._recorder.record(
            tokens, hook_points, agent_id=agent_id, event_revision=event_revision,
            context_receipt_id=context_receipt_id, memory_input_ids=memory_input_ids,
            token_provenance=token_provenance, check_divergence=check_divergence,
        )

    def check_parity(self, tokens: list[int], hook_points: tuple[str, ...]) -> bool:
        return self._recorder.check_parity(tokens, hook_points)

    def profile(self, traces: list[ExecutionTrace], *, hook_point: str,
                layer: int) -> list[NeuronStats]:
        return neuron_stats(traces, hook_point=hook_point, layer=layer)

    def ablate(self, tokens: list[int], *, hook_point: str, layer: int, token_pos: int,
               kind: str, replacement: list[float] | None = None,
               strength: float = 1.0) -> InterventionResult:
        return run_ablation(self.runtime, tokens, hook_point=hook_point, layer=layer,
                             token_pos=token_pos, kind=kind, replacement=replacement,
                             strength=strength)

    def patch(self, clean_tokens: list[int], corrupted_tokens: list[int], *, hook_point: str,
              layer: int, token_pos: int) -> InterventionResult:
        return run_activation_patch(self.runtime, clean_tokens, corrupted_tokens,
                                     hook_point=hook_point, layer=layer, token_pos=token_pos)

    def black_box_counterfactual(self, *, memory_id: str, tokens_with: list[int],
                                  tokens_without: list[int]) -> BlackBoxCounterfactual:
        """checklist 1/9.2 (NMO-008, NMO-207/208): L1 fallback for a caller with no hooked
        activations to inspect, or one that deliberately wants to stay output-only. Works
        against any runtime regardless of what capabilities() reports, including a backend
        with zero supported hook points."""
        return run_black_box_counterfactual(self.runtime, memory_id, tokens_with, tokens_without)

    def receipt(self, *, claim: str, confidence: float, kind: str = "capture",
                score: float | None = None, effect: float | None = None,
                controls: tuple[str, ...] = ()) -> MechanisticReceipt:
        """Always authority='none' (ADR 0005); constructing with anything else raises, the
        same guarantee every other entry point into this package has."""
        return MechanisticReceipt(schema_id=SCHEMA_ID, execution_id=str(uuid.uuid4()),
                                   claim=claim, confidence=confidence, kind=kind,
                                   tenant=self.tenant, score=score, effect=effect,
                                   controls=controls)


def new_rng(seed: int) -> random.Random:
    """AGENTS.md: 'randomness goes through an injected RNG, never global `random`.' A small
    convenience so an SDK caller doesn't reach for the global module by habit."""
    return random.Random(seed)
