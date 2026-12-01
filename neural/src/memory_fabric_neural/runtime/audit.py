"""Access and export audit log (checklist 8.2: 'audit access and export'). Append-only by
design -- there is no method to remove or edit an entry, matching this repository's event-log
philosophy (AGENTS.md principle 3) at the scale of one in-process log for this package.

Checklist 8.2 also asks to 'prevent immutable logs from containing sensitive recoverable
content.' Because there is no removal method, anything written here is permanent for the
process's lifetime -- `resource` must stay a short reference (a trace/memory/session id),
never the content itself. Every field this log actually stores (tenant, agent_id, capability,
resource, allowed, reason, timestamp) is an identifier, a boolean or a short reason string --
no hash of content and no raw payload is ever written here, so there is no metadata/hash
leakage channel to assess beyond the identifiers themselves, which are not secret."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .permissions import Capability, TenantCredential

#: A generous but finite cap on what a reference identifier should ever need to be. Not a
#: content classifier -- just the structural signal that catches a caller accidentally logging
#: a whole serialized payload instead of an id.
MAX_RESOURCE_IDENTIFIER_LENGTH = 200


class RawContentInAuditLogError(ValueError):
    pass


def _assert_resource_is_a_reference(resource: str) -> None:
    if len(resource) > MAX_RESOURCE_IDENTIFIER_LENGTH:
        raise RawContentInAuditLogError(
            f"resource identifier is {len(resource)} characters, exceeding the "
            f"{MAX_RESOURCE_IDENTIFIER_LENGTH}-character cap for a reference id -- this looks "
            f"like raw content, not an identifier, and this log has no way to remove it once "
            f"written"
        )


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
        _assert_resource_is_a_reference(resource)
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
