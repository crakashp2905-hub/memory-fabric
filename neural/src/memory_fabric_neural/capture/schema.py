"""Execution trace schema (checklist 3.3: 'version execution, trace, component, intervention and
analysis schemas'; checklist 3.2: 'validate shapes, numerical finiteness, coverage, alignment
and parity before accepting a trace'). A trace that fails validate_trace() is never accepted
into any downstream analysis -- callers must check the returned problem list is empty."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field

from ..runtime.base import ForwardResult
from ..runtime.registry import ModelIdentity

SCHEMA_ID = "memory-fabric-neural.execution-trace.v1"


@dataclass
class ExecutionTrace:
    schema_id: str
    execution_id: str
    tenant: str
    model_digest: str
    tokens: list[int]
    hook_points: tuple[str, ...]
    activations: list[dict] = field(default_factory=list)

    @classmethod
    def from_forward_result(cls, *, tenant: str, identity: ModelIdentity, tokens: list[int],
                             hook_points: tuple[str, ...], result: ForwardResult) -> "ExecutionTrace":
        activations = [
            {
                "hook_point": p.hook_point, "layer": p.layer, "shape": list(p.shape),
                "token_span": list(p.token_span), "values": p.values,
            }
            for p in result.captured
        ]
        return cls(
            schema_id=SCHEMA_ID, execution_id=str(uuid.uuid4()), tenant=tenant,
            model_digest=identity.digest(), tokens=list(tokens), hook_points=tuple(hook_points),
            activations=activations,
        )


def validate_trace(trace: ExecutionTrace, *, expected_hook_points: tuple[str, ...]) -> list[str]:
    """Returns a list of problems; empty means the trace may be accepted downstream."""
    problems: list[str] = []
    if trace.schema_id != SCHEMA_ID:
        problems.append(f"unexpected schema_id {trace.schema_id!r}")
    if not trace.tokens:
        problems.append("trace has no tokens")

    seen_hook_points = {a["hook_point"] for a in trace.activations}
    for hp in expected_hook_points:
        if hp not in seen_hook_points:
            problems.append(f"coverage: no activation recorded for requested hook point {hp!r}")

    for a in trace.activations:
        values = a["values"]
        shape = a["shape"]
        expected_len = math.prod(shape) if shape else 0
        if len(values) != expected_len:
            problems.append(f"shape mismatch at layer {a['layer']} ({a['hook_point']}): "
                             f"{len(values)} values vs shape {shape}")
        span = a["token_span"]
        if not (0 <= span[0] < span[1] <= len(trace.tokens)):
            problems.append(f"token_span {span} out of range for {len(trace.tokens)} tokens")
        for v in values:
            if not math.isfinite(v):
                problems.append(f"non-finite value at layer {a['layer']} ({a['hook_point']})")
                break
    return problems
