"""Execution trace schema (checklist 3.3: 'version execution, trace, component, intervention and
analysis schemas'; checklist 3.2: 'validate shapes, numerical finiteness, coverage, alignment
and parity before accepting a trace'). A trace that fails validate_trace() is never accepted
into any downstream analysis -- callers must check the returned problem list is empty.

v2 (checklist 3.3, NMO-041..047) adds: binding to agent/event-revision/context-receipt/memory
inputs; token-span provenance for retrieved memories, tool outputs, system instructions and user
input, each markable `uncertain` for repeated/overlapping/truncated/summarized/compressed spans;
explicit capture-coverage/error reporting (never silently zero -- NMO-047: a hook point that
could not be captured is recorded as MISSING, not omitted); and retention/erasure metadata.
AGENTS.md rule 10 (schema changes are explicit and versioned): SCHEMA_ID bumped to v2, with
migrate_v1_to_v2 for any v1-shaped record already on disk."""

from __future__ import annotations

import enum
import math
import uuid
from dataclasses import dataclass, field

from ..runtime.base import ForwardResult
from ..runtime.registry import ModelIdentity

SCHEMA_ID = "memory-fabric-neural.execution-trace.v2"
SCHEMA_ID_V1 = "memory-fabric-neural.execution-trace.v1"

#: checklist 3.3 NMO-042: where a token span's content came from.
TOKEN_SOURCES = ("retrieved_memory", "tool_output", "system_instruction", "user_input",
                 "model_output")

#: checklist 3.3 NMO-045: how strong a claimed relationship's evidence is. Used wherever this
#: package reports a relationship between a memory/component and an outcome (receipts,
#: attribution) -- never silently treated as "observed" unless it is.
class RelationshipStrength(enum.Enum):
    OBSERVED = "observed"
    CORRELATED = "correlated"
    EXPERIMENTALLY_SUPPORTED = "experimentally_supported"
    HYPOTHESIZED = "hypothesized"


@dataclass
class TokenProvenance:
    """checklist 3.3 NMO-042/043: one token span's source, with the uncertainty flag NMO-043
    requires for repeated/overlapping/truncated/summarized/compressed/multi-turn context."""

    token_span: tuple[int, int]
    source: str
    memory_id: str | None = None
    uncertain: bool = False
    uncertainty_reason: str = ""

    def __post_init__(self) -> None:
        if self.source not in TOKEN_SOURCES:
            raise ValueError(f"unknown token source {self.source!r}; known: {TOKEN_SOURCES}")
        if self.uncertain and not self.uncertainty_reason:
            raise ValueError("uncertain=True requires a non-empty uncertainty_reason")


@dataclass
class CaptureCoverage:
    """checklist 3.3 NMO-044/047: what was actually captured versus what was asked for, and
    why anything is missing. NMO-047: 'never equate missing trace data with zero influence' --
    enforced by making `missing_hook_points` a first-class field every consumer must check,
    rather than letting an absent activation silently read as zero."""

    requested_hook_points: tuple[str, ...] = field(default_factory=tuple)
    captured_hook_points: tuple[str, ...] = field(default_factory=tuple)
    missing_hook_points: tuple[str, ...] = field(default_factory=tuple)
    errors: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_request(cls, requested: tuple[str, ...], captured: tuple[str, ...],
                      errors: tuple[str, ...] = ()) -> "CaptureCoverage":
        missing = tuple(hp for hp in requested if hp not in captured)
        return cls(requested_hook_points=requested, captured_hook_points=captured,
                    missing_hook_points=missing, errors=errors)


@dataclass
class RetentionMetadata:
    """checklist 3.3 NMO-046: erasure/retention semantics for a trace. Mirrors the core event
    log's own retention vocabulary rather than inventing a new one."""

    erasure_eligible: bool = True
    retention_class: str = "standard"


#: checklist 3.3: "version execution, trace, component, intervention and analysis schemas" --
#: a component is one addressable site inside a model that a trace, intervention or analysis
#: result can refer to: (hook_point, layer, neuron), with neuron=None meaning the whole
#: layer/hook_point rather than one unit.
COMPONENT_SCHEMA_ID = "memory-fabric-neural.component.v1"


@dataclass(frozen=True)
class ComponentIdentifier:
    hook_point: str
    layer: int
    neuron: int | None = None
    schema_id: str = COMPONENT_SCHEMA_ID

    def to_dict(self) -> dict:
        return {"schema_id": self.schema_id, "hook_point": self.hook_point,
                "layer": self.layer, "neuron": self.neuron}

    @classmethod
    def from_dict(cls, record: dict) -> "ComponentIdentifier":
        if record.get("schema_id") != COMPONENT_SCHEMA_ID:
            raise ValueError(f"unexpected component schema_id {record.get('schema_id')!r}")
        return cls(hook_point=record["hook_point"], layer=record["layer"],
                    neuron=record.get("neuron"))


@dataclass
class ExecutionTrace:
    schema_id: str
    execution_id: str
    tenant: str
    model_digest: str
    tokens: list[int]
    hook_points: tuple[str, ...]
    activations: list[dict] = field(default_factory=list)
    agent_id: str | None = None
    event_revision: str | None = None
    context_receipt_id: str | None = None
    memory_input_ids: tuple[str, ...] = field(default_factory=tuple)
    token_provenance: list[TokenProvenance] = field(default_factory=list)
    coverage: CaptureCoverage | None = None
    retention: RetentionMetadata = field(default_factory=RetentionMetadata)

    @classmethod
    def from_forward_result(cls, *, tenant: str, identity: ModelIdentity, tokens: list[int],
                             hook_points: tuple[str, ...], result: ForwardResult,
                             agent_id: str | None = None, event_revision: str | None = None,
                             context_receipt_id: str | None = None,
                             memory_input_ids: tuple[str, ...] = (),
                             token_provenance: list[TokenProvenance] | None = None,
                             capture_errors: tuple[str, ...] = (),
                             retention: RetentionMetadata | None = None) -> "ExecutionTrace":
        activations = [
            {
                "hook_point": p.hook_point, "layer": p.layer, "shape": list(p.shape),
                "token_span": list(p.token_span), "values": p.values,
            }
            for p in result.captured
        ]
        captured_hooks = tuple(sorted({str(a["hook_point"]) for a in activations}))
        coverage = CaptureCoverage.from_request(hook_points, captured_hooks, capture_errors)
        return cls(
            schema_id=SCHEMA_ID, execution_id=str(uuid.uuid4()), tenant=tenant,
            model_digest=identity.digest(), tokens=list(tokens), hook_points=tuple(hook_points),
            activations=activations, agent_id=agent_id, event_revision=event_revision,
            context_receipt_id=context_receipt_id, memory_input_ids=tuple(memory_input_ids),
            token_provenance=token_provenance or [], coverage=coverage,
            retention=retention or RetentionMetadata(),
        )


def migrate_v1_to_v2(record: dict) -> dict:
    """checklist 3.3 NMO-046: schema compatibility. A v1 record has no agent/coverage/retention
    fields; migration fills the v2-required ones with the least-claiming defaults (coverage
    computed from the activations actually present, retention defaulting to the most
    conservative 'standard, erasure-eligible')."""
    if record.get("schema_id") != SCHEMA_ID_V1:
        raise ValueError(f"not a v1 record: {record.get('schema_id')!r}")
    migrated = dict(record)
    captured = tuple(sorted({str(a["hook_point"]) for a in record.get("activations", [])}))
    migrated["schema_id"] = SCHEMA_ID
    migrated["agent_id"] = None
    migrated["event_revision"] = None
    migrated["context_receipt_id"] = None
    migrated["memory_input_ids"] = ()
    migrated["token_provenance"] = []
    migrated["coverage"] = CaptureCoverage.from_request(tuple(record.get("hook_points", ())),
                                                         captured)
    migrated["retention"] = RetentionMetadata()
    return migrated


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
    if trace.coverage is not None:
        for hp in trace.coverage.missing_hook_points:
            problems.append(f"coverage: {hp!r} requested but marked missing "
                             f"(NMO-047: not treated as zero influence)")

    for tp in trace.token_provenance:
        span = tp.token_span
        if not (0 <= span[0] < span[1] <= len(trace.tokens)):
            problems.append(f"token_provenance span {span} out of range for "
                             f"{len(trace.tokens)} tokens")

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
