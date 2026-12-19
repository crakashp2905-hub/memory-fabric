"""The provider contract: references, capabilities, receipts and refusals.

Every boundary object here is versioned (`CONTRACT_VERSION`) and validated when
it is built, so a malformed reference fails where it enters, not three calls
later inside a provider.

The governance ledger (the MemoryGovFabric event log) stays authoritative. A
provider is a *linked external store*: the gateway writes copies into it and
reads hits back out of it, and every hit is checked against the ledger before
it is returned. Nothing a provider says can raise a memory's authority.
"""

from __future__ import annotations

__stability__ = "experimental"

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

CONTRACT_VERSION = "1"

_ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,200}$")


class Capability(str, Enum):
    """What a provider can do. Absent means *not supported*, never *assumed*."""

    READ = "read"
    WRITE = "write"
    UPDATE = "update"
    DELETE = "delete"
    SEARCH = "search"
    LIST = "list"
    EXPORT = "export"
    CAS = "cas"
    """Conditional write on an expected revision, enforced by the provider."""
    DELETE_CONFIRMATION = "delete_confirmation"
    """A delete can be confirmed by reading the record back as absent."""
    NATIVE_PROVENANCE = "native_provenance"
    TENANT_ISOLATION = "tenant_isolation"
    """Each namespace is a separate container on the provider side."""
    CHANGE_FEED = "change_feed"
    RELIABLE_ACK = "reliable_ack"
    """A successful write response means the write is applied and readable."""
    ACTION_INTERCEPTION = "action_interception"


ENFORCE_REQUIRES: frozenset[Capability] = frozenset({
    Capability.READ, Capability.WRITE, Capability.DELETE, Capability.SEARCH,
    Capability.LIST, Capability.RELIABLE_ACK, Capability.TENANT_ISOLATION,
})
"""Without these the gateway cannot enforce, and refuses to enter `enforce` mode."""


def check_id(value: str, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise ValueError(f"{what} must match {_ID.pattern}, got {value!r}")
    return value


@dataclass(frozen=True)
class MemoryRef:
    """Where one copy of a memory lives: tenant, provider instance, namespace, id, revision."""

    tenant: str
    provider: str
    namespace: str
    external_id: str
    revision: int | None = None

    def __post_init__(self) -> None:
        check_id(self.tenant, "tenant")
        check_id(self.provider, "provider")
        check_id(self.namespace, "namespace")
        check_id(self.external_id, "external_id")
        if self.revision is not None and (isinstance(self.revision, bool)
                                          or not isinstance(self.revision, int)
                                          or self.revision < 1):
            raise ValueError(f"revision must be a positive int, got {self.revision!r}")

    def to_json(self) -> dict[str, Any]:
        return {"contract": CONTRACT_VERSION, "tenant": self.tenant, "provider": self.provider,
                "namespace": self.namespace, "external_id": self.external_id,
                "revision": self.revision}

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "MemoryRef":
        if str(data.get("contract", "")) != CONTRACT_VERSION:
            raise ValueError(f"unsupported MemoryRef contract {data.get('contract')!r}")
        rev = data.get("revision")
        return MemoryRef(str(data["tenant"]), str(data["provider"]), str(data["namespace"]),
                         str(data["external_id"]), None if rev is None else int(rev))


@dataclass(frozen=True)
class ProviderRecord:
    """One record as a provider holds it."""

    external_id: str
    text: str
    revision: int
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderInfo:
    name: str
    version: str
    instance: str
    capabilities: frozenset[Capability]
    qualified: bool
    """True only for a provider version the gateway was tested against end to end."""
    notes: tuple[str, ...] = ()

    def missing(self, required: frozenset[Capability]) -> list[str]:
        return sorted(c.value for c in required - self.capabilities)

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "instance": self.instance,
                "capabilities": sorted(c.value for c in self.capabilities),
                "qualified": self.qualified, "notes": list(self.notes)}


class ProviderError(Exception):
    """A provider call that did not clearly succeed.

    `kind` is one of: timeout, unavailable, rate_limited, conflict, not_found,
    invalid, unsupported. `applied` is what the gateway knows about the effect:
    False (it did not happen), True, or None (unknown: the request may have
    been applied before the failure, so the result is *ambiguous*).
    """

    RETRYABLE = frozenset({"timeout", "unavailable", "rate_limited"})

    def __init__(self, kind: str, detail: str = "", *, applied: bool | None = False,
                 retry_after_ms: int | None = None) -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail
        self.applied = applied
        self.retry_after_ms = retry_after_ms

    @property
    def retryable(self) -> bool:
        return self.kind in self.RETRYABLE


@dataclass(frozen=True)
class Refusal:
    """A typed refusal: a stable code, a human detail, and what would change it."""

    code: str
    detail: str
    remedy: str = ""

    def to_json(self) -> dict[str, str]:
        return {"contract": CONTRACT_VERSION, "code": self.code, "detail": self.detail,
                "remedy": self.remedy}


class GatewayRefused(Exception):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(f"{refusal.code}: {refusal.detail}")
        self.refusal = refusal


@dataclass(frozen=True)
class OperationReceipt:
    """What happened to one operation, in the ledger and at the provider.

    `status`: acknowledged (provider confirmed), pending (queued, will retry),
    ambiguous (the provider may or may not have applied it; the next delivery
    reads it back before deciding), dead_letter (gave up; needs an operator),
    refused (the gateway refused it), unconfirmed (the provider reported success
    but cannot confirm, e.g. a delete without read-back).
    """

    op: str
    memory_id: str | None
    version: int | None
    status: str
    ref: MemoryRef | None = None
    attempts: int = 0
    detail: str = ""
    refusal: Refusal | None = None
    warnings: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {"contract": CONTRACT_VERSION, "op": self.op, "memory_id": self.memory_id,
                "version": self.version, "status": self.status,
                "ref": self.ref.to_json() if self.ref else None, "attempts": self.attempts,
                "detail": self.detail,
                "refusal": self.refusal.to_json() if self.refusal else None,
                "warnings": list(self.warnings)}


def _check_version(data: Mapping[str, Any], what: str) -> None:
    if str(data.get("contract", "")) != CONTRACT_VERSION:
        raise ValueError(f"unsupported {what} contract {data.get('contract')!r}")


def _positive(value: Any, what: str, optional: bool = True) -> None:
    if value is None and optional:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{what} must be a positive int, got {value!r}")


SOURCE_KINDS = frozenset({"agent", "tool", "document", "transcript", "peer", "external"})
DECISION_KINDS = frozenset({"action", "decision", "gate"})


@dataclass(frozen=True)
class SourceRef:
    """Who or what first observed or wrote something: an origin, never a transformer."""

    kind: str
    source_id: str
    tenant: str
    observed_at_ms: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in SOURCE_KINDS:
            raise ValueError(f"source kind must be one of {sorted(SOURCE_KINDS)}, got {self.kind!r}")
        check_id(self.source_id, "source_id")
        check_id(self.tenant, "tenant")
        _positive(self.observed_at_ms, "observed_at_ms")

    def to_json(self) -> dict[str, Any]:
        return {"contract": CONTRACT_VERSION, "type": "SourceRef", "kind": self.kind,
                "source_id": self.source_id, "tenant": self.tenant,
                "observed_at_ms": self.observed_at_ms}

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "SourceRef":
        _check_version(data, "SourceRef")
        at = data.get("observed_at_ms")
        return SourceRef(str(data["kind"]), str(data["source_id"]), str(data["tenant"]),
                         None if at is None else int(at))


@dataclass(frozen=True)
class EvidenceRef:
    """One exact memory version used as evidence, and where a copy of it lives if known."""

    memory_id: str
    version: int
    tenant: str
    ref: MemoryRef | None = None

    def __post_init__(self) -> None:
        check_id(self.memory_id, "memory_id")
        _positive(self.version, "version", optional=False)
        check_id(self.tenant, "tenant")
        if self.ref is not None and self.ref.tenant != self.tenant:
            raise ValueError("an EvidenceRef's MemoryRef must be in the same tenant")

    def to_json(self) -> dict[str, Any]:
        return {"contract": CONTRACT_VERSION, "type": "EvidenceRef", "memory_id": self.memory_id,
                "version": self.version, "tenant": self.tenant,
                "ref": self.ref.to_json() if self.ref else None}

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "EvidenceRef":
        _check_version(data, "EvidenceRef")
        ref = data.get("ref")
        return EvidenceRef(str(data["memory_id"]), int(data["version"]), str(data["tenant"]),
                           MemoryRef.from_json(ref) if ref else None)


@dataclass(frozen=True)
class DecisionRef:
    """A recorded decision, gated action or gate record that relied on evidence."""

    decision_id: str
    kind: str
    tenant: str
    seq: int | None = None

    def __post_init__(self) -> None:
        check_id(self.decision_id, "decision_id")
        if self.kind not in DECISION_KINDS:
            raise ValueError(f"decision kind must be one of {sorted(DECISION_KINDS)}, "
                             f"got {self.kind!r}")
        check_id(self.tenant, "tenant")
        _positive(self.seq, "seq")

    def to_json(self) -> dict[str, Any]:
        return {"contract": CONTRACT_VERSION, "type": "DecisionRef",
                "decision_id": self.decision_id, "kind": self.kind, "tenant": self.tenant,
                "seq": self.seq}

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "DecisionRef":
        _check_version(data, "DecisionRef")
        seq = data.get("seq")
        return DecisionRef(str(data["decision_id"]), str(data["kind"]), str(data["tenant"]),
                           None if seq is None else int(seq))


@dataclass(frozen=True)
class CoverageReport:
    """What a component saw, what it could not see, and whether that adds up to complete.

    `complete` is True only when nothing is unobserved and nothing is unknown:
    a report can never claim completeness while naming a gap.
    """

    scope: str
    observed: tuple[str, ...]
    unobserved: tuple[str, ...]
    unknowns: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.scope, str) or not self.scope:
            raise ValueError("a CoverageReport needs a scope")
        for name in ("observed", "unobserved", "unknowns"):
            value = getattr(self, name)
            if isinstance(value, str) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"{name} must be a sequence of strings")

    @property
    def complete(self) -> bool:
        return not self.unobserved and not self.unknowns

    def to_json(self) -> dict[str, Any]:
        return {"contract": CONTRACT_VERSION, "type": "CoverageReport", "scope": self.scope,
                "observed": list(self.observed), "unobserved": list(self.unobserved),
                "unknowns": list(self.unknowns), "complete": self.complete}

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "CoverageReport":
        _check_version(data, "CoverageReport")
        report = CoverageReport(str(data["scope"]), tuple(data.get("observed", ())),
                                tuple(data.get("unobserved", ())), tuple(data.get("unknowns", ())))
        if "complete" in data and bool(data["complete"]) != report.complete:
            raise ValueError("a CoverageReport cannot claim completeness while naming a gap")
        return report


_PARSERS: dict[str, Any] = {"SourceRef": SourceRef.from_json, "EvidenceRef": EvidenceRef.from_json,
                            "DecisionRef": DecisionRef.from_json,
                            "CoverageReport": CoverageReport.from_json}


def parse_contract(data: Mapping[str, Any]) -> Any:
    """Parse a typed boundary object by its `type`, refusing other contract versions."""
    if not isinstance(data, Mapping):
        raise ValueError("a contract object must be a JSON object")
    kind = data.get("type")
    if kind == "MemoryRef" or (kind is None and "external_id" in data):
        return MemoryRef.from_json(data)
    parser = _PARSERS.get(str(kind))
    if parser is None:
        raise ValueError(f"unknown contract type {kind!r}")
    return parser(data)
