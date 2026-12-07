"""Memory-to-component and component-to-claim binding (checklist 5.1, NMO-086/087): 'associate
external memories with token spans, neurons, features, heads and circuits' and 'associate
internal components with generated claim/output spans and decision scores.' These bindings are
structural (derived from the trace's own token_provenance and activation records), not causal
claims -- they say where a memory's tokens landed in the trace, not that the model's output
depended on them; that causal question belongs to attribution.py's D_j and the interaction
functions in mediation.py, which this module feeds."""

from __future__ import annotations

from dataclasses import dataclass

from ..capture.schema import ExecutionTrace, RelationshipStrength


@dataclass(frozen=True)
class ComponentRef:
    hook_point: str
    layer: int
    token_span: tuple[int, int]


@dataclass(frozen=True)
class MemoryComponentBinding:
    memory_id: str
    component: ComponentRef
    strength: RelationshipStrength = RelationshipStrength.OBSERVED


@dataclass(frozen=True)
class ClaimComponentBinding:
    claim_span: tuple[int, int]
    component: ComponentRef
    decision_score: float


def _spans_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def bind_memories_to_components(trace: ExecutionTrace) -> list[MemoryComponentBinding]:
    """checklist 5.1 NMO-086. For every token_provenance entry that names a memory_id, bind it
    to every captured activation whose token_span overlaps that provenance span. The binding's
    strength is OBSERVED -- the overlap itself is directly observed in the trace, not inferred --
    which is a weaker claim than causal attribution and must not be read as one."""
    bindings = []
    for tp in trace.token_provenance:
        if tp.memory_id is None:
            continue
        for a in trace.activations:
            span = (a["token_span"][0], a["token_span"][1])
            if _spans_overlap(tp.token_span, span):
                component = ComponentRef(a["hook_point"], a["layer"], span)
                bindings.append(MemoryComponentBinding(tp.memory_id, component))
    return bindings


def bind_components_to_claim(trace: ExecutionTrace, *, claim_span: tuple[int, int],
                              decision_score_fn) -> list[ClaimComponentBinding]:
    """checklist 5.1 NMO-087. `decision_score_fn(activation_dict) -> float` lets the caller
    supply whatever decision-relevance score they have (e.g. a correlation with the model's
    output, computed elsewhere); this function only does the span matching and packaging."""
    bindings = []
    for a in trace.activations:
        span = (a["token_span"][0], a["token_span"][1])
        if _spans_overlap(claim_span, span):
            component = ComponentRef(a["hook_point"], a["layer"], span)
            bindings.append(ClaimComponentBinding(claim_span, component, decision_score_fn(a)))
    return bindings
