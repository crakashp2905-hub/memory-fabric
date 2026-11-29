"""Mechanistic receipts (ADR 0005 / checklist 8.3): 'cannot satisfy ActionGate evidence
requirements by themselves.' Enforced here, not left to caller discipline -- a receipt with any
authority other than "none" cannot be constructed."""

from __future__ import annotations

from dataclasses import dataclass, field

SCHEMA_ID = "memory-fabric-neural.mechanistic-receipt.v1"


@dataclass(frozen=True)
class MechanisticReceipt:
    schema_id: str
    execution_id: str
    claim: str
    confidence: float
    authority: str = "none"
    supporting_trace_ids: tuple[str, ...] = field(default_factory=tuple)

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
