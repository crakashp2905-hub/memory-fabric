"""Tenant-bound permissions (checklist 8.2): 'enforce tenant-bound credentials and separate
capture/read/intervention/export permissions.' Four distinct capabilities, not one all-or-
nothing flag -- a credential that can capture traces should not automatically be able to run
interventions or export data, since those have very different blast radii."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field


class Capability(enum.Enum):
    CAPTURE = "capture"
    READ = "read"
    INTERVENE = "intervene"
    EXPORT = "export"


@dataclass(frozen=True)
class TenantCredential:
    tenant: str
    agent_id: str
    capabilities: frozenset[Capability] = field(default_factory=frozenset)

    def can(self, capability: Capability) -> bool:
        return capability in self.capabilities


class PermissionDeniedError(PermissionError):
    def __init__(self, credential: TenantCredential, capability: Capability) -> None:
        super().__init__(
            f"tenant {credential.tenant!r} agent {credential.agent_id!r} lacks "
            f"{capability.value!r} (has: {sorted(c.value for c in credential.capabilities)})"
        )
        self.credential = credential
        self.capability = capability


class CrossTenantAccessError(PermissionError):
    def __init__(self, credential: TenantCredential, resource_tenant: str) -> None:
        super().__init__(
            f"credential for tenant {credential.tenant!r} cannot act on a resource "
            f"owned by tenant {resource_tenant!r}"
        )


def require(credential: TenantCredential, capability: Capability, *,
            resource_tenant: str | None = None) -> None:
    """checklist 8.2's two enforcement points in one call: the credential must both carry the
    requested capability AND, when a resource's own tenant is given, match it -- a credential
    is never allowed to act across tenants no matter which capabilities it holds."""
    if resource_tenant is not None and resource_tenant != credential.tenant:
        raise CrossTenantAccessError(credential, resource_tenant)
    if not credential.can(capability):
        raise PermissionDeniedError(credential, capability)
