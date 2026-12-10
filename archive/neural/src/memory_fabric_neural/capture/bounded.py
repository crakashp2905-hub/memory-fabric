"""Bounded capture (checklist 3.2, NMO-034): 'support streaming, selective capture, sampling,
bounded buffers, top-k retention and precision policy.' Operates on an already-built
ExecutionTrace's activation list -- it is a post-processing policy, not a change to how the
reference backend computes activations, so it applies the same way to any future real backend's
trace output."""

from __future__ import annotations

import random
from dataclasses import dataclass

from .schema import ExecutionTrace


@dataclass(frozen=True)
class CapturePolicy:
    """`max_buffer`: drop activations beyond this count (streaming/bounded-buffer). `sample_rate`:
    keep each activation independently with this probability (selective capture/sampling).
    `top_k_by_magnitude`: if set, keep only the top-k activations by mean absolute value
    (top-k retention) after any sampling. `precision`: 'full' keeps values as-is; 'truncated'
    rounds to 4 decimal places (a cheap stand-in for a real quantization policy)."""

    max_buffer: int | None = None
    sample_rate: float = 1.0
    top_k_by_magnitude: int | None = None
    precision: str = "full"

    def __post_init__(self) -> None:
        if not 0.0 <= self.sample_rate <= 1.0:
            raise ValueError(f"sample_rate must be in [0, 1], got {self.sample_rate}")
        if self.precision not in ("full", "truncated"):
            raise ValueError(f"unknown precision policy {self.precision!r}")


def _magnitude(activation: dict) -> float:
    values = activation["values"]
    return sum(abs(v) for v in values) / len(values) if values else 0.0


def apply_capture_policy(trace: ExecutionTrace, policy: CapturePolicy, *,
                          rng: random.Random) -> ExecutionTrace:
    """Returns a new ExecutionTrace with the policy applied; never mutates the input trace,
    so the original (full, unbounded) capture remains available to a caller that kept it."""
    activations = list(trace.activations)

    if policy.sample_rate < 1.0:
        activations = [a for a in activations if rng.random() < policy.sample_rate]

    if policy.top_k_by_magnitude is not None:
        activations = sorted(activations, key=_magnitude, reverse=True)[:policy.top_k_by_magnitude]

    if policy.max_buffer is not None:
        activations = activations[:policy.max_buffer]

    if policy.precision == "truncated":
        activations = [
            {**a, "values": [round(v, 4) for v in a["values"]]} for a in activations
        ]

    return ExecutionTrace(
        schema_id=trace.schema_id, execution_id=trace.execution_id, tenant=trace.tenant,
        model_digest=trace.model_digest, tokens=trace.tokens, hook_points=trace.hook_points,
        activations=activations, agent_id=trace.agent_id, event_revision=trace.event_revision,
        context_receipt_id=trace.context_receipt_id, memory_input_ids=trace.memory_input_ids,
        token_provenance=trace.token_provenance, coverage=trace.coverage,
        retention=trace.retention,
    )
