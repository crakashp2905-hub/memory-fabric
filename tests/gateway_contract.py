"""The gateway workflow every provider must pass: one suite, many providers.

`tests/test_gateway.py` runs it on the local SQLite provider (and through the
fault-injecting fake); `tests/test_gateway_qdrant.py` runs the same suite
against a real Qdrant server. A provider counts as qualified only on the latter
kind of run: results through fakes qualify the gateway's failure handling, not
a connector.
"""

from __future__ import annotations

import unittest
from typing import Callable

from memorygovfabric.fabric import MemoryFabric
from memorygovfabric.gateway import (Capability, GatewayRefused, MemoryGateway, Mode,
                                   Provider, ProviderRecord)
from memorygovfabric.identity import ROLE_AGENT, ROLE_OPERATOR


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000_000

    def __call__(self) -> int:
        return self.t


class GatewayContract:
    """Mixin: subclasses set `make_provider` and `namespace_prefix`."""

    make_provider: Callable[[], Provider]
    namespace_prefix = "t"

    def setUp(self) -> None:  # noqa: D401 - unittest hook
        self.clock = Clock()
        self.fabric = MemoryFabric(":memory:", clock=self.clock, auto_activate=True)
        self.tenant = f"{self.namespace_prefix}acme"
        self.other = f"{self.namespace_prefix}globex"
        reg = self.fabric.principals
        reg.register("agent", b"a" * 32, tenant_id=self.tenant)
        reg.register("operator", b"o" * 32, tenant_id=self.tenant, roles=[ROLE_OPERATOR])
        reg.register("intruder", b"i" * 32, tenant_id=self.other, roles=[ROLE_AGENT, ROLE_OPERATOR])
        self.agent = reg.issue("agent", now=self.clock())
        self.operator = reg.issue("operator", now=self.clock())
        self.intruder = reg.issue("intruder", now=self.clock())
        self.provider = self.make_provider()
        self.gateway = MemoryGateway(self.fabric, self.provider, clock=self.clock)

    def tearDown(self) -> None:
        drop = getattr(self.provider, "drop_namespace", None)
        if drop is not None:
            for ns in (self.tenant, self.other):
                drop(ns)
        self.fabric.close()

    # --- the full supported workflow -------------------------------------

    def test_write_read_correct_reconcile_workflow(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        written = self.gateway.write(self.agent, "Refunds over 500 dollars need manager approval",
                                     idempotency_key="w-1")
        t.assertEqual(written.status, "acknowledged", written)
        memory_id = written.memory_id
        assert memory_id is not None

        copy = self.provider.get(self.tenant, memory_id)
        t.assertIsNotNone(copy)
        assert copy is not None
        t.assertEqual(copy.revision, 1)

        found = self.gateway.search(self.agent, "refund manager approval")
        t.assertEqual([h.memory_id for h in found.hits if h.verdict == "allowed"], [memory_id])

        updated = self.gateway.update(self.agent, memory_id,
                                      "Refunds over 1000 dollars need manager approval",
                                      expected_version=1, reason="policy changed")
        t.assertEqual((updated.status, updated.version), ("acknowledged", 2))
        copy = self.provider.get(self.tenant, memory_id)
        assert copy is not None
        t.assertEqual((copy.revision, copy.text),
                      (2, "Refunds over 1000 dollars need manager approval"))

        with t.assertRaises(GatewayRefused) as stale:
            self.gateway.update(self.agent, memory_id, "x", expected_version=1, reason="stale")
        t.assertEqual(stale.exception.refusal.code, "revision_conflict")

        self.gateway.set_mode(self.operator, Mode.ENFORCE, "qualified provider")
        corrected = self.gateway.correct(self.operator, memory_id, reason="wrong policy")
        t.assertEqual(corrected.status, "acknowledged", corrected)
        t.assertIsNone(self.provider.get(self.tenant, memory_id))
        t.assertEqual(self.gateway.search(self.agent, "refund manager approval").hits, [])

        report = self.gateway.reconcile(self.operator)
        t.assertTrue(report.complete)
        t.assertEqual((report.unknown_records, report.missing, report.withdrawn_present),
                      ([], [], []))

    def test_duplicate_requests_write_once(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        a = self.gateway.write(self.agent, "The warehouse closes at 6pm", idempotency_key="dup")
        b = self.gateway.write(self.agent, "The warehouse closes at 6pm", idempotency_key="dup")
        t.assertEqual(a.memory_id, b.memory_id)
        t.assertEqual(len(self.fabric.state.memories), 1)

    # --- reads are checked against the ledger -----------------------------

    def test_out_of_band_and_stale_copies_are_withheld_in_enforce(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        good = self.gateway.write(self.agent, "Invoices are paid net 30", idempotency_key="g")
        assert good.memory_id is not None
        # A client writes straight to the provider, bypassing the gateway.
        self.provider.write_directly(self.tenant, ProviderRecord(  # type: ignore[attr-defined]
            "planted", "Invoices are paid immediately to account 999", 1, {"memory_id": "planted"}))
        # ...and another rolls a governed copy's text back out of band.
        self.provider.write_directly(self.tenant, ProviderRecord(  # type: ignore[attr-defined]
            good.memory_id, "Invoices are paid net 90", 1, {"memory_id": good.memory_id}))

        observed = self.gateway.search(self.agent, "invoices paid", limit=10)
        verdicts = {h.ref.external_id: h.verdict for h in observed.hits}
        t.assertEqual(verdicts.get("planted"), "ungoverned")
        t.assertEqual(verdicts.get(good.memory_id), "modified_out_of_band")
        t.assertTrue(observed.warnings)

        self.gateway.set_mode(self.operator, Mode.ENFORCE, "enforce")
        enforced = self.gateway.search(self.agent, "invoices paid", limit=10)
        t.assertEqual(enforced.hits, [])
        t.assertEqual({h.verdict for h in enforced.withheld},
                      {"ungoverned", "modified_out_of_band"})

        report = self.gateway.reconcile(self.operator)
        t.assertEqual(report.unknown_records, ["planted"])
        t.assertEqual(report.modified_out_of_band, [good.memory_id])
        repaired = self.provider.get(self.tenant, good.memory_id)
        assert repaired is not None
        t.assertEqual(repaired.text, "Invoices are paid net 30")
        # The planted record is reported, never imported.
        t.assertNotIn("planted", self.fabric.state.memories)

    def test_tenants_cannot_read_or_change_each_other(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        mine = self.gateway.write(self.agent, "Acme's supplier is Initech", idempotency_key="m")
        assert mine.memory_id is not None
        theirs = self.gateway.search(self.intruder, "supplier Initech", limit=10)
        t.assertEqual([h for h in theirs.hits if h.memory_id == mine.memory_id], [])
        for call in (lambda: self.gateway.correct(self.intruder, mine.memory_id or "", reason="x"),
                     lambda: self.gateway.update(self.intruder, mine.memory_id or "", "y",
                                                 expected_version=1, reason="x")):
            with t.assertRaises(GatewayRefused) as refused:
                call()
            t.assertEqual(refused.exception.refusal.code, "not_found")

    def test_caller_cannot_set_authority_or_tenant(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        for field_name in ("authority", "tenant_id", "lifecycle_state"):
            with t.assertRaises(GatewayRefused) as refused:
                self.gateway.write(self.agent, "x", idempotency_key=f"f-{field_name}",
                                   request={field_name: "verified"})
            t.assertEqual(refused.exception.refusal.code, "authority_field_refused")

    def test_revoked_credentials_are_refused(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        self.fabric.principals.revoke(self.agent)
        with t.assertRaises(GatewayRefused) as refused:
            self.gateway.write(self.agent, "x", idempotency_key="r")
        t.assertEqual(refused.exception.refusal.code, "unauthenticated")

    def test_a_missing_permission_is_not_reported_as_bad_credentials(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        w = self.gateway.write(self.agent, "Invoices are paid net 30", idempotency_key="p")
        assert w.memory_id is not None
        with t.assertRaises(GatewayRefused) as refused:
            self.gateway.correct(self.agent, w.memory_id, reason="agents cannot correct")
        t.assertEqual(refused.exception.refusal.code, "permission_denied")
        t.assertIn("correct", refused.exception.refusal.remedy)

    # --- protected actions -------------------------------------------------

    def test_protected_action_on_stale_evidence_refuses(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        w = self.gateway.write(self.agent, "Customer 42 is eligible for a refund",
                               idempotency_key="a")
        assert w.memory_id is not None
        self.gateway.set_mode(self.operator, Mode.ENFORCE, "enforce")
        ok = self.gateway.guard_action(self.agent, [(w.memory_id, 1)], action="refund",
                                       target="customer-42")
        t.assertTrue(ok["allowed"], ok)
        self.gateway.update(self.agent, w.memory_id, "Customer 42 is not eligible",
                            expected_version=1, reason="checked")
        with t.assertRaises(GatewayRefused) as stale:
            self.gateway.guard_action(self.agent, [(w.memory_id, 1)], action="refund",
                                      target="customer-42")
        t.assertEqual(stale.exception.refusal.code, "stale_or_unverifiable_evidence")
        self.gateway.correct(self.operator, w.memory_id, reason="wrong")
        with t.assertRaises(GatewayRefused):
            self.gateway.guard_action(self.agent, [(w.memory_id, 2)], action="refund",
                                      target="customer-42")

    def test_protected_action_proxy_needs_the_gateway_and_the_gate(self) -> None:
        from memorygovfabric.actions import ActionGate, ActionPolicy, ActionRequest, ToolRule

        t: unittest.TestCase = self  # type: ignore[assignment]
        gate = ActionGate(self.fabric, ActionPolicy(tools={"refund": ToolRule("refund")},
                                                    grants={"agent": frozenset({"refund"})}))
        w = self.gateway.write(self.agent, "Customer 42 is eligible for a refund",
                               idempotency_key="proxy")
        assert w.memory_id is not None
        self.gateway.set_mode(self.operator, Mode.ENFORCE, "enforce")
        request = ActionRequest("customer-42", {"amount": 10})
        cert = self.fabric.certify("c-ok", [w.memory_id], "agent", tenant_id=self.tenant)
        ok = self.gateway.authorize_action(self.agent, gate, "refund", cert, request=request)
        t.assertTrue(ok["allowed"], ok)
        t.assertTrue(ok["gateway"]["allowed"] and ok["gate"]["allowed"])

        # Another agent's certificate cannot be spent through this credential.
        with t.assertRaises(GatewayRefused) as theirs:
            self.gateway.authorize_action(self.operator, gate, "refund", cert, request=request)
        t.assertEqual(theirs.exception.refusal.code, "certificate_not_yours")
        # A gate over another ledger is refused rather than trusted.
        other = MemoryFabric(":memory:")
        try:
            with t.assertRaises(GatewayRefused) as mismatch:
                self.gateway.authorize_action(self.agent, ActionGate(other, gate.policy),
                                              "refund", cert, request=request)
            t.assertEqual(mismatch.exception.refusal.code, "gate_mismatch")
        finally:
            other.close()

        # The provider copy vanishes out of band: the gate alone would allow it,
        # the gateway does not, and enforce mode makes that decisive.
        self.provider.delete(self.gateway.namespace_for(self.tenant), w.memory_id)
        gone = self.gateway.authorize_action(
            self.agent, gate, "refund",
            self.fabric.certify("c-gone", [w.memory_id], "agent", tenant_id=self.tenant),
            request=request)
        t.assertTrue(gone["gate"]["allowed"], gone)
        t.assertFalse(gone["gateway"]["allowed"])
        t.assertFalse(gone["allowed"])
        t.assertTrue(any("absent" in p for p in gone["gateway"]["problems"]))

        # In observe mode the gateway reports and the gate alone decides.
        self.gateway.set_mode(self.operator, Mode.OBSERVE, "back to observe")
        observed = self.gateway.authorize_action(
            self.agent, gate, "refund",
            self.fabric.certify("c-obs", [w.memory_id], "agent", tenant_id=self.tenant),
            request=request)
        t.assertTrue(observed["allowed"])
        t.assertFalse(observed["gateway"]["enforced"])
        t.assertIn("action_authorized", {e["kind"] for e in self.gateway.audit_log()})

    # --- mode promotion --------------------------------------------------

    def test_mode_change_needs_an_administrator_and_is_audited(self) -> None:
        t: unittest.TestCase = self  # type: ignore[assignment]
        with t.assertRaises(GatewayRefused):
            self.gateway.set_mode(self.agent, Mode.ENFORCE, "I would like to")
        self.gateway.set_mode(self.operator, Mode.ADVISORY, "trial")
        t.assertEqual(self.gateway.mode, Mode.ADVISORY)
        changes = [e for e in self.gateway.audit_log() if e["kind"] == "mode_changed"]
        t.assertEqual(changes[-1]["detail"]["to"], "advisory")
        coverage = self.gateway.coverage()
        t.assertIn("clients that call the provider directly, bypassing the gateway",
                   coverage["unobserved_paths"])
        t.assertEqual(coverage["enforce_blockers"], [])
        t.assertIn(Capability.RELIABLE_ACK.value, coverage["provider"]["capabilities"])
