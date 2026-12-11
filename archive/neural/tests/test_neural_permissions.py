"""NMO Phase VI P0 (checklist 8.2): tenant-bound credentials and separate capture/read/
intervene/export permissions, plus the access audit log."""

from __future__ import annotations

import unittest

from memory_fabric_neural.runtime.audit import AccessAuditLog, RawContentInAuditLogError
from memory_fabric_neural.runtime.permissions import (
    Capability,
    CrossTenantAccessError,
    PermissionDeniedError,
    TenantCredential,
    require,
)


class TenantIdReusesTheCoresFormatRule(unittest.TestCase):
    """checklist 2: 'reuse existing ... tenancy ... contracts.' TenantCredential's tenant id
    must stay valid for src/memory_fabric/tenancy.py's TenantRouter, which uses it as a
    directory name."""

    def test_a_well_formed_tenant_id_is_accepted(self) -> None:
        TenantCredential("tenant-a", "agent-1")  # no raise

    def test_an_uppercase_tenant_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TenantCredential("Tenant-A", "agent-1")

    def test_an_empty_tenant_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TenantCredential("", "agent-1")

    def test_a_tenant_id_starting_with_a_separator_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TenantCredential("-escape", "agent-1")

    def test_an_overlong_tenant_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TenantCredential("a" * 65, "agent-1")


class CapabilitySeparation(unittest.TestCase):
    def test_a_credential_with_only_capture_cannot_intervene(self) -> None:
        cred = TenantCredential("tenant-a", "agent-1", frozenset({Capability.CAPTURE}))
        with self.assertRaises(PermissionDeniedError):
            require(cred, Capability.INTERVENE)

    def test_a_credential_with_the_right_capability_passes(self) -> None:
        cred = TenantCredential("tenant-a", "agent-1", frozenset({Capability.READ}))
        require(cred, Capability.READ)  # no exception

    def test_capabilities_are_independent_not_all_or_nothing(self) -> None:
        cred = TenantCredential("tenant-a", "agent-1",
                                frozenset({Capability.CAPTURE, Capability.READ}))
        require(cred, Capability.CAPTURE)
        require(cred, Capability.READ)
        with self.assertRaises(PermissionDeniedError):
            require(cred, Capability.EXPORT)


class TenantBinding(unittest.TestCase):
    def test_a_credential_cannot_act_on_another_tenants_resource(self) -> None:
        cred = TenantCredential("tenant-a", "agent-1", frozenset(Capability))
        with self.assertRaises(CrossTenantAccessError):
            require(cred, Capability.READ, resource_tenant="tenant-b")

    def test_tenant_check_applies_even_with_every_capability_granted(self) -> None:
        cred = TenantCredential("tenant-a", "agent-1", frozenset(Capability))
        require(cred, Capability.EXPORT, resource_tenant="tenant-a")  # own tenant: fine
        with self.assertRaises(CrossTenantAccessError):
            require(cred, Capability.EXPORT, resource_tenant="tenant-z")


class AuditLog(unittest.TestCase):
    def test_every_check_can_be_recorded_allowed_or_denied(self) -> None:
        log = AccessAuditLog()
        cred = TenantCredential("tenant-a", "agent-1", frozenset({Capability.READ}))
        log.record(cred, Capability.READ, "trace-1", allowed=True)
        log.record(cred, Capability.EXPORT, "trace-1", allowed=False, reason="missing capability")
        self.assertEqual(len(log.entries()), 2)
        self.assertEqual(len(log.denied()), 1)

    def test_entries_can_be_filtered_by_tenant(self) -> None:
        log = AccessAuditLog()
        a = TenantCredential("tenant-a", "agent-1", frozenset({Capability.READ}))
        b = TenantCredential("tenant-b", "agent-2", frozenset({Capability.READ}))
        log.record(a, Capability.READ, "x", allowed=True)
        log.record(b, Capability.READ, "y", allowed=True)
        self.assertEqual(len(log.for_tenant("tenant-a")), 1)

    def test_the_log_has_no_way_to_remove_an_entry(self) -> None:
        log = AccessAuditLog()
        self.assertFalse(hasattr(log, "delete"))
        self.assertFalse(hasattr(log, "clear"))
        self.assertFalse(hasattr(log, "remove"))

    def test_a_resource_identifier_within_the_cap_is_accepted(self) -> None:
        log = AccessAuditLog()
        cred = TenantCredential("tenant-a", "agent-1", frozenset({Capability.READ}))
        log.record(cred, Capability.READ, "trace-" + "x" * 50, allowed=True)
        self.assertEqual(len(log.entries()), 1)

    def test_a_resource_that_looks_like_raw_content_is_rejected(self) -> None:
        log = AccessAuditLog()
        cred = TenantCredential("tenant-a", "agent-1", frozenset({Capability.READ}))
        with self.assertRaises(RawContentInAuditLogError):
            log.record(cred, Capability.READ, "x" * 500, allowed=True)
        self.assertEqual(len(log.entries()), 0)  # the rejected call never got appended


if __name__ == "__main__":
    unittest.main()
