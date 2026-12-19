"""Gateway contract on the local provider, and failure handling through the fake."""

from __future__ import annotations

import unittest

from memorygovfabric.gateway import (Capability, FaultInjectingProvider, GatewayRefused,
                                   LocalSQLiteProvider, MemoryGateway, MemoryRef, Mode,
                                   OperationReceipt, ProviderError)
from tests.gateway_contract import GatewayContract


class LocalProviderContract(GatewayContract, unittest.TestCase):
    make_provider = staticmethod(lambda: LocalSQLiteProvider())


class FakeProviderContract(GatewayContract, unittest.TestCase):
    """The same suite through the fault injector with no faults scheduled."""

    make_provider = staticmethod(lambda: FaultInjectingProvider(LocalSQLiteProvider()))


class FailureHandling(unittest.TestCase):
    def setUp(self) -> None:
        base = GatewayContract()
        base.make_provider = lambda: FaultInjectingProvider(LocalSQLiteProvider())  # type: ignore[method-assign]
        base.setUp()
        self.base = base
        self.gw: MemoryGateway = base.gateway
        self.p: FaultInjectingProvider = base.provider  # type: ignore[assignment]
        self.inner: LocalSQLiteProvider = self.p.inner  # type: ignore[assignment]

    def tearDown(self) -> None:
        self.base.tearDown()

    def advance(self, ms: int) -> None:
        self.base.clock.t += ms

    def test_lost_response_is_ambiguous_then_confirmed_by_read_back(self) -> None:
        self.p.inject("put", "timeout_after")
        r = self.gw.write(self.base.agent, "Shipping to Canada takes 5 days", idempotency_key="k")
        self.assertEqual(r.status, "ambiguous")
        assert r.memory_id is not None
        # It did land; the gateway does not know yet.
        self.assertIsNotNone(self.inner.get(self.base.tenant, r.memory_id))
        puts_before = self.p.calls["put"]
        self.advance(10_000)
        [settled] = self.gw.deliver()
        self.assertEqual(settled.status, "acknowledged")
        self.assertIn("read-back", settled.detail)
        # Confirmed by reading, not by writing a second time.
        self.assertEqual(self.p.calls["put"], puts_before)

    def test_failure_before_the_effect_retries_with_backoff(self) -> None:
        self.p.inject("put", "unavailable", "rate_limited")
        r = self.gw.write(self.base.agent, "Returns need a receipt", idempotency_key="k")
        self.assertEqual(r.status, "pending")
        self.assertEqual(self.gw.deliver(), [], "not due before the backoff")
        self.advance(1_000)
        self.assertEqual(self.gw.deliver()[0].status, "pending")
        self.advance(1_000)
        self.assertEqual(self.gw.deliver()[0].status, "acknowledged")

    def test_persistent_failure_dead_letters_and_an_operator_can_retry(self) -> None:
        self.gw.max_attempts = 3
        self.p.inject("put", "unavailable", "unavailable", "unavailable")
        r = self.gw.write(self.base.agent, "VAT is 20 percent", idempotency_key="k")
        for _ in range(4):
            self.advance(60_000)
            self.gw.deliver()
        [row] = self.gw.outbox(["dead_letter"])
        self.assertEqual(row["memory_id"], r.memory_id)
        self.assertEqual(row["attempts"], 3)
        self.assertTrue(any(e["kind"] == "dead_letter" for e in self.gw.audit_log()))
        with self.assertRaises(GatewayRefused):
            self.gw.retry_dead_letter(self.base.agent, row["id"])
        retried = self.gw.retry_dead_letter(self.base.operator, row["id"])
        self.assertEqual(retried.status, "acknowledged")

    def test_a_newer_version_supersedes_an_undelivered_older_one(self) -> None:
        self.p.inject("put", "unavailable")
        r = self.gw.write(self.base.agent, "Office opens at 8", idempotency_key="k")
        assert r.memory_id is not None
        self.gw.update(self.base.agent, r.memory_id, "Office opens at 9", expected_version=1,
                       reason="new hours")
        self.advance(60_000)
        self.gw.deliver()
        states = {(row["version"], row["state"]) for row in self.gw.outbox()}
        self.assertIn((1, "superseded"), states)
        self.assertIn((2, "acknowledged"), states)
        copy = self.inner.get(self.base.tenant, r.memory_id)
        assert copy is not None
        self.assertEqual((copy.revision, copy.text), (2, "Office opens at 9"))

    def test_delete_whose_response_was_lost_is_confirmed_absent(self) -> None:
        r = self.gw.write(self.base.agent, "Promo code SAVE10 is live", idempotency_key="k")
        assert r.memory_id is not None
        self.p.inject("delete", "timeout_after")
        c = self.gw.correct(self.base.operator, r.memory_id, reason="expired")
        self.assertEqual(c.status, "ambiguous")
        self.advance(10_000)
        [settled] = self.gw.deliver()
        self.assertEqual(settled.status, "acknowledged")
        self.assertIsNone(self.inner.get(self.base.tenant, r.memory_id))

    def test_provider_down_fails_protected_actions_closed(self) -> None:
        r = self.gw.write(self.base.agent, "Account 7 may be refunded", idempotency_key="k")
        assert r.memory_id is not None
        self.gw.set_mode(self.base.operator, Mode.ENFORCE, "enforce")
        self.p.inject("health", "unavailable")
        with self.assertRaises(GatewayRefused) as refused:
            self.gw.guard_action(self.base.agent, [(r.memory_id, 1)], action="refund",
                                 target="account-7")
        self.assertIn("provider unreachable", refused.exception.refusal.detail)

    def test_observe_mode_reports_but_does_not_block_actions(self) -> None:
        r = self.gw.write(self.base.agent, "Account 8 may be refunded", idempotency_key="k")
        assert r.memory_id is not None
        verdict = self.gw.guard_action(self.base.agent, [(r.memory_id, 99)], action="refund",
                                       target="account-8")
        self.assertFalse(verdict["allowed"])
        self.assertEqual(verdict["mode"], "observe")

    def test_screened_write_is_not_forwarded_in_enforce(self) -> None:
        self.gw.set_mode(self.base.operator, Mode.ENFORCE, "enforce")
        secret = "the deploy key is AKIA" + "ABCDEFGHIJKLMNOP"
        r = self.gw.write(self.base.agent, secret, idempotency_key="k")
        self.assertEqual(r.status, "refused")
        assert r.refusal is not None and r.memory_id is not None
        self.assertEqual(r.refusal.code, "screened")
        self.assertIsNone(self.inner.get(self.base.tenant, r.memory_id))

    def test_reconcile_finds_a_ledger_memory_the_provider_never_got(self) -> None:
        # The crash window: the ledger write committed, the outbox row did not.
        self.gw.write(self.base.agent, "first", idempotency_key="k1")
        orphan = self.base.fabric.remember(agent_id="agent", content="Orphaned fact",
                                           tenant_id=self.base.tenant)
        report = self.gw.reconcile(self.base.operator, repair=True)
        self.assertEqual(report.missing, [orphan])
        self.assertIsNotNone(self.inner.get(self.base.tenant, orphan))

    def test_incomplete_reconcile_says_so(self) -> None:
        self.gw.write(self.base.agent, "x", idempotency_key="k")
        self.p.inject("list", "unavailable")
        report = self.gw.reconcile(self.base.operator)
        self.assertFalse(report.complete)
        self.assertIn("unavailable", report.error)
        self.assertTrue(self.gw.coverage()["never_synced"])

    def test_enforce_is_refused_without_required_capabilities(self) -> None:
        weak = FaultInjectingProvider(LocalSQLiteProvider(),
                                      drop_capabilities=[Capability.RELIABLE_ACK])
        gw = MemoryGateway(self.base.fabric, weak, clock=self.base.clock)
        with self.assertRaises(GatewayRefused) as refused:
            gw.set_mode(self.base.operator, Mode.ENFORCE, "try")
        self.assertEqual(refused.exception.refusal.code, "provider_not_enforceable")
        self.assertEqual(gw.mode, Mode.OBSERVE)
        self.assertIn("reliable_ack", gw.coverage()["enforce_blockers"])


class LatencyBenchmark(unittest.TestCase):
    def test_the_benchmark_runs_all_three_arms_and_recovers(self) -> None:
        from benchmarks.gateway_latency import run
        result = run("local", "", n=5, seed=0)
        self.assertEqual(set(result["arms"]), {"direct", "inline", "gateway"})
        for arm in result["arms"].values():
            self.assertEqual(arm["write"]["n"], 5)
            self.assertEqual(arm["write"]["errors"], 0)
        self.assertEqual(result["recovery"]["acknowledged_after_drain"], 20)


class ContractObjects(unittest.TestCase):
    def test_memory_ref_round_trips_and_validates(self) -> None:
        ref = MemoryRef("acme", "qdrant", "acme", "01ABC", 3)
        self.assertEqual(MemoryRef.from_json(ref.to_json()), ref)
        for bad in (dict(tenant="a b"), dict(revision=0), dict(external_id="")):
            args = {"tenant": "acme", "provider": "p", "namespace": "n", "external_id": "x",
                    "revision": 1, **bad}
            with self.assertRaises(ValueError):
                MemoryRef(**args)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            MemoryRef.from_json({**ref.to_json(), "contract": "0"})

    def test_provider_error_classifies_retryable(self) -> None:
        self.assertTrue(ProviderError("timeout").retryable)
        self.assertFalse(ProviderError("conflict").retryable)
        receipt = OperationReceipt("put", "m", 1, "pending")
        self.assertEqual(receipt.to_json()["contract"], "1")


if __name__ == "__main__":
    unittest.main()
