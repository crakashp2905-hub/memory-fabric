"""Per-tenant provider credentials: routing, rotation, revocation, no secret in exports (CP14-02).

The offline classes use one local provider per tenant. `QdrantScopedTokens`
runs against a Qdrant started with an API key and `jwt_rbac: true`
(MF_TEST_QDRANT_AUTH_URL, MF_TEST_QDRANT_AUTH_KEY): each tenant's provider
holds a JWT scoped to its own collection, and the test shows the server, not
only the gateway, refusing that token on another tenant's collection.
"""

from __future__ import annotations

import base64
import json
import os
import time
import unittest
import uuid

from memorygovfabric.fabric import MemoryFabric
from memorygovfabric.gateway import (GatewayRefused, LocalSQLiteProvider, MemoryGateway, Mode,
                                   ProviderError, QdrantProvider, TenantProviders,
                                   qdrant_scoped_token)
from memorygovfabric.identity import ROLE_OPERATOR

from tests.gateway_contract import Clock, GatewayContract

SENTINEL = "-".join(("tenant", "credential", "sentinel"))  # stands in for a per-tenant token


class _Tracked:
    """A tenant's provider handle: its own credential over that tenant's store.

    Rotating a credential changes the handle, not the data, as with a real
    provider whose collection outlives any one token.
    """

    def __init__(self, backing: LocalSQLiteProvider, credential: str) -> None:
        self.backing = backing
        self.credential = credential

    def __getattr__(self, name: str) -> object:
        return getattr(self.backing, name)

    def __repr__(self) -> str:
        return "_Tracked(credential hidden)"


class Routing(unittest.TestCase):
    def setUp(self) -> None:
        self.built: list[str] = []
        self.generation = 0
        stores: dict[str, LocalSQLiteProvider] = {}

        def factory(namespace: str) -> _Tracked:
            self.built.append(namespace)
            backing = stores.setdefault(namespace, LocalSQLiteProvider())
            return _Tracked(backing, f"{SENTINEL}-{namespace}-{self.generation}")

        self.router = TenantProviders(factory, probe_namespace="probe")
        self.clock = Clock()
        self.fabric = MemoryFabric(":memory:", clock=self.clock, auto_activate=True)
        self.addCleanup(self.fabric.close)
        reg = self.fabric.principals
        reg.register("a", b"a" * 32, tenant_id="acme")
        reg.register("b", b"b" * 32, tenant_id="globex")
        reg.register("ops", b"o" * 32, tenant_id="acme", roles=[ROLE_OPERATOR])
        self.a = reg.issue("a", now=self.clock())
        self.b = reg.issue("b", now=self.clock())
        self.ops = reg.issue("ops", now=self.clock())
        self.gateway = MemoryGateway(self.fabric, self.router, clock=self.clock)

    def test_each_tenant_has_its_own_provider_and_credential(self) -> None:
        wa = self.gateway.write(self.a, "Acme refunds need approval", idempotency_key="1")
        wb = self.gateway.write(self.b, "Globex refunds are automatic", idempotency_key="1")
        pa, pb = self.router.provider("acme"), self.router.provider("globex")
        self.assertIsNot(pa, pb)
        self.assertNotEqual(pa.credential, pb.credential)  # type: ignore[attr-defined]
        self.assertIsNotNone(pa.get("acme", str(wa.memory_id)))
        self.assertIsNotNone(pb.get("globex", str(wb.memory_id)))
        with self.assertRaises(ProviderError):  # globex's handle has no acme namespace
            pb.get("acme", str(wa.memory_id))

    def test_rotation_builds_a_new_provider_from_the_factory(self) -> None:
        self.gateway.write(self.a, "x", idempotency_key="1")
        before = self.router.provider("acme")
        self.generation += 1
        self.router.rotate("acme")
        after = self.router.provider("acme")
        self.assertIsNot(before, after)
        self.assertTrue(after.credential.endswith("-1"))  # type: ignore[attr-defined]
        self.assertEqual(self.built.count("acme"), 2)

    def test_revocation_fails_closed_and_restore_reopens(self) -> None:
        w = self.gateway.write(self.a, "Customer 7 may be refunded", idempotency_key="1")
        assert w.memory_id is not None
        self.gateway.set_mode(self.ops, Mode.ENFORCE, "enforce")
        self.router.revoke("acme")
        with self.assertRaises(ProviderError) as revoked:
            self.router.get("acme", w.memory_id)
        self.assertEqual(revoked.exception.kind, "invalid")
        self.assertIs(revoked.exception.applied, False)
        with self.assertRaises(GatewayRefused):
            self.gateway.guard_action(self.a, [(w.memory_id, 1)], action="refund", target="c7")
        # The other tenant is unaffected.
        self.gateway.write(self.b, "Globex note", idempotency_key="2")
        self.router.restore("acme")
        ok = self.gateway.guard_action(self.a, [(w.memory_id, 1)], action="refund", target="c7")
        self.assertTrue(ok["allowed"], ok)

    def test_no_credential_reaches_repr_info_audit_coverage_or_outbox(self) -> None:
        self.gateway.write(self.a, "x", idempotency_key="1")
        self.gateway.reconcile(self.ops)
        exported = json.dumps([repr(self.router), repr(self.router.info()),
                               self.gateway.audit_log(), self.gateway.coverage(),
                               self.gateway.outbox()], default=str)
        self.assertNotIn(SENTINEL, exported)


class Egress(unittest.TestCase):
    def test_a_host_outside_the_allowlist_is_refused(self) -> None:
        allowed = {"qdrant.internal"}
        QdrantProvider("https://qdrant.internal:6333", allowed_hosts=allowed)
        with self.assertRaises(ValueError):
            QdrantProvider("https://169.254.169.254/", allowed_hosts=allowed)


class ScopedToken(unittest.TestCase):
    def test_claims_name_only_the_given_collections(self) -> None:
        token = qdrant_scoped_token("signing", ["mf_acme"], access="r", expires_at_s=100)
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        self.assertEqual(claims, {"access": [{"collection": "mf_acme", "access": "r"}],
                                  "exp": 100})
        with self.assertRaises(ValueError):
            qdrant_scoped_token("signing", [], expires_at_s=100)
        with self.assertRaises(ValueError):
            qdrant_scoped_token("signing", ["c"], access="manage", expires_at_s=100)


AUTH_URL = os.environ.get("MF_TEST_QDRANT_AUTH_URL")
AUTH_KEY = os.environ.get("MF_TEST_QDRANT_AUTH_KEY")


def _scoped_factory(admin: QdrantProvider) -> TenantProviders:
    assert AUTH_URL and AUTH_KEY

    def factory(namespace: str) -> QdrantProvider:
        token = qdrant_scoped_token(AUTH_KEY, [admin._collection(namespace)],
                                    expires_at_s=int(time.time()) + 600)
        return QdrantProvider(AUTH_URL, api_key=token)

    return TenantProviders(factory, probe_namespace="probe")


@unittest.skipUnless(AUTH_URL and AUTH_KEY, "needs MF_TEST_QDRANT_AUTH_URL and _KEY")
class QdrantScopedTokens(unittest.TestCase):
    def setUp(self) -> None:
        assert AUTH_URL and AUTH_KEY
        self.admin = QdrantProvider(AUTH_URL, api_key=AUTH_KEY)
        prefix = "t" + uuid.uuid4().hex[:8]
        self.ns_a, self.ns_b = prefix + "acme", prefix + "globex"
        for ns in (self.ns_a, self.ns_b):
            self.admin.ensure_namespace(ns)
            self.addCleanup(self.admin.drop_namespace, ns)
        self.router = _scoped_factory(self.admin)

    def test_the_server_refuses_a_tenant_token_on_another_tenants_collection(self) -> None:
        from memorygovfabric.gateway import ProviderRecord

        a = self.router.provider(self.ns_a)
        a.put(self.ns_a, ProviderRecord("m1", "acme text", 1, {}))
        self.assertIsNotNone(a.get(self.ns_a, "m1"))
        for call in (lambda: a.get(self.ns_b, "m1"),
                     lambda: a.put(self.ns_b, ProviderRecord("m2", "x", 1, {})),
                     lambda: a.list(self.ns_b, None, 10)):
            with self.assertRaises(ProviderError) as refused:
                call()
            self.assertEqual(refused.exception.kind, "invalid")
            self.assertIn("403", refused.exception.detail)

    def test_a_scoped_token_cannot_create_a_collection(self) -> None:
        with self.assertRaises(ProviderError):
            self.router.provider(self.ns_a).ensure_namespace(self.ns_a + "x")

    def test_an_expired_token_is_refused(self) -> None:
        assert AUTH_URL and AUTH_KEY
        stale = QdrantProvider(AUTH_URL, api_key=qdrant_scoped_token(
            AUTH_KEY, [self.admin._collection(self.ns_a)], expires_at_s=int(time.time()) - 3600))
        with self.assertRaises(ProviderError):
            stale.list(self.ns_a, None, 10)


@unittest.skipUnless(AUTH_URL and AUTH_KEY, "needs MF_TEST_QDRANT_AUTH_URL and _KEY")
class QdrantTenantContract(GatewayContract, unittest.TestCase):
    """The whole gateway contract, each tenant on its own scoped Qdrant token."""

    namespace_prefix = "t" + uuid.uuid4().hex[:8]

    def make_provider(self) -> TenantProviders:  # type: ignore[override]
        assert AUTH_URL and AUTH_KEY
        self.admin = QdrantProvider(AUTH_URL, api_key=AUTH_KEY)
        for ns in (self.namespace_prefix + "acme", self.namespace_prefix + "globex"):
            self.admin.ensure_namespace(ns)
        return _scoped_factory(self.admin)

    def tearDown(self) -> None:
        for ns in (self.tenant, self.other):
            self.admin.drop_namespace(ns)
        self.fabric.close()


if __name__ == "__main__":
    unittest.main()
