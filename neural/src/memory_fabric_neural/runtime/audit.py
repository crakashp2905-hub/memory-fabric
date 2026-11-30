"""Access and export audit log (checklist 8.2: 'audit access and export'). Append-only by
design -- there is no method to remove or edit an entry, matching this repository's event-log
philosophy (AGENTS.md principle 3) at the scale of one in-process log for this package."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .permissions import Capability, TenantCredential


@dataclass(frozen=True)
class AccessRecord:
    tenant: str
    agent_id: str
    capability: Capability
    resource: str
    allowed: bool
    reason: str
    timestamp: float


class AccessAuditLog:
    def __init__(self) -> None:
        self._records: list[AccessRecord] = []

    def record(self, credential: TenantCredential, capability: Capability, resource: str, *,
               allowed: bool, reason: str = "") -> AccessRecord:
        entry = AccessRecord(credential.tenant, credential.agent_id, capability, resource,
                              allowed, reason, time.time())
        self._records.append(entry)
        return entry

    def entries(self) -> tuple[AccessRecord, ...]:
        return tuple(self._records)

    def for_tenant(self, tenant: str) -> tuple[AccessRecord, ...]:
        return tuple(r for r in self._records if r.tenant == tenant)

    def denied(self) -> tuple[AccessRecord, ...]:
        return tuple(r for r in self._records if not r.allowed)
