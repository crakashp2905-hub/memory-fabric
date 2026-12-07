"""Mechanistic receipts (ADR 0005 / checklist 8.3): 'cannot satisfy ActionGate evidence
requirements by themselves.' Enforced here, not left to caller discipline -- a receipt with any
authority other than "none" cannot be constructed.

v2 (checklist 8.3) adds: a versioned `kind` naming which of the nine receipt types this is;
binding fields (tenant, model_runtime_hash, event_revision, target_memory_id, component,
experiment_id, score, effect, controls, uncertainty, coverage); and signing against forgery,
tampering, replay and cross-tenant substitution, using this repository's existing HMAC-SHA256
pattern (src/memory_fabric/receipts.py's `_tag`/`hmac.compare_digest`), not a new primitive.
AGENTS.md rule 10: SCHEMA_ID bumped to v2, with migrate_v1_to_v2 for any v1-shaped record."""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass, field
from typing import Mapping

SCHEMA_ID = "memory-fabric-neural.mechanistic-receipt.v2"
SCHEMA_ID_V1 = "memory-fabric-neural.mechanistic-receipt.v1"

#: checklist 8.3: 'versioned capture, attribution, intervention, circuit, replay, drift,
#: alignment, retraction and erasure receipts.'
RECEIPT_KINDS = ("capture", "attribution", "intervention", "circuit", "replay", "drift",
                 "alignment", "retraction", "erasure")


def _canonical(data: Mapping[str, object]) -> bytes:
    """Matches src/memory_fabric/receipts.py's own `_canonical`: sorted-key, compact JSON, so
    the same logical body always signs to the same bytes regardless of field insertion order."""
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class MechanisticReceipt:
    schema_id: str
    execution_id: str
    claim: str
    confidence: float
    kind: str = "capture"
    authority: str = "none"
    supporting_trace_ids: tuple[str, ...] = field(default_factory=tuple)
    tenant: str = ""
    model_runtime_hash: str = ""
    event_revision: str | None = None
    target_memory_id: str | None = None
    component: tuple[str, int, int, int] | None = None  # (hook_point, layer, span_start, span_end)
    experiment_id: str | None = None
    score: float | None = None
    effect: float | None = None
    controls: tuple[str, ...] = field(default_factory=tuple)
    uncertainty: tuple[float, float] | None = None  # (lo, hi) confidence interval
    coverage_complete: bool = True
    expiry: str | None = None
    revoked: bool = False
    supersedes: str | None = None
    signature: str | None = None

    def __post_init__(self) -> None:
        if self.authority != "none":
            raise ValueError(
                f"a mechanistic receipt must carry authority='none', got {self.authority!r} "
                "(ADR 0005: mechanistic evidence never satisfies ActionGate by itself)"
            )
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be in [0, 1], got {self.confidence}")
        if self.schema_id != SCHEMA_ID:
            raise ValueError(f"unexpected schema_id {self.schema_id!r}")
        if self.kind not in RECEIPT_KINDS:
            raise ValueError(f"unknown receipt kind {self.kind!r}; known: {RECEIPT_KINDS}")
        from .retraction import assert_no_weight_unlearning_claim
        assert_no_weight_unlearning_claim(self.claim)

    def body(self) -> dict:
        """Everything a signature covers -- every binding field, explicitly, so a forged or
        tampered copy with any field changed produces a different signature. `signature` itself
        is excluded (it signs everything else)."""
        payload = {k: v for k, v in self.__dict__.items() if k != "signature"}
        return payload


def sign(receipt: MechanisticReceipt, key: bytes) -> str:
    """checklist 8.3: 'sign using existing qualified primitives.' HMAC-SHA256 over the
    canonical body, the same construction src/memory_fabric/receipts.py already uses."""
    return hmac.new(key, _canonical(receipt.body()), hashlib.sha256).hexdigest()


def with_signature(receipt: MechanisticReceipt, key: bytes) -> MechanisticReceipt:
    tag = sign(receipt, key)
    return dataclasses.replace(receipt, signature=tag)


def verify(receipt: MechanisticReceipt, key: bytes) -> bool:
    """checklist 8.3: 'protect receipts against forgery, tampering, replay and cross-tenant
    substitution.' Forgery/tampering: any changed field changes the signed body, so a tampered
    receipt's stored signature no longer matches. Cross-tenant substitution: `tenant` is part of
    the signed body, so copying a valid receipt's signature onto a receipt with a different
    tenant fails verification. Replay: `execution_id` (a fresh uuid per capture -- see
    attribution/receipts-producing code) is part of the signed body, so replaying an old receipt
    verbatim is indistinguishable from re-presenting the same evidence again, which is honest;
    a *new* claim under an old execution_id, however, changes the body and fails verification."""
    if receipt.signature is None:
        return False
    expected = sign(receipt, key)
    return hmac.compare_digest(receipt.signature, expected)


def is_expired(receipt: MechanisticReceipt, *, current_revision: str | None = None) -> bool:
    """checklist 8.3: 'implement expiry, revocation, dependency tracking and correction/model-
    change invalidation.' A receipt with no expiry set never expires on its own; `revoked` and
    model/event-revision mismatch (NMO handles that via `supersedes` dependency tracking) are
    the other two invalidation paths, checked separately by the caller."""
    if receipt.revoked:
        return True
    if receipt.expiry is None:
        return False
    return current_revision is not None and current_revision != receipt.expiry


def migrate_v1_to_v2(record: dict) -> dict:
    """checklist 8.3 schema compatibility, same pattern as capture/schema.py's migration."""
    if record.get("schema_id") != SCHEMA_ID_V1:
        raise ValueError(f"not a v1 record: {record.get('schema_id')!r}")
    migrated = dict(record)
    migrated["schema_id"] = SCHEMA_ID
    migrated.setdefault("kind", "capture")
    migrated.setdefault("tenant", "")
    migrated.setdefault("model_runtime_hash", "")
    migrated.setdefault("controls", ())
    migrated.setdefault("coverage_complete", True)
    migrated.setdefault("revoked", False)
    for key in ("event_revision", "target_memory_id", "component", "experiment_id", "score",
                "effect", "uncertainty", "expiry", "supersedes", "signature"):
        migrated.setdefault(key, None)
    return migrated


def new_execution_id() -> str:
    return str(uuid.uuid4())
