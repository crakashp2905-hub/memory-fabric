"""Incident lifecycle, from finding to verified recovery, on one store and a peer.

The scenario the checklist names (§5): a deliberately incorrect policy is
written once and spread -- derived by two agents, cited, used as evidence for
an action, sent to a peer that is offline. An independent branch on a correct
source must stay available throughout. One operator takes it from the finding
to VERIFIED; the incident refuses to verify while the peer has not
acknowledged, and refuses to close before it verifies.
"""

from __future__ import annotations

import json
import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
from memorygovfabric.blast_radius import impact
from memorygovfabric.events import EventType
from memorygovfabric.governance.firewall import (Firewall, rule_capabilities_must_be_granted,
                                               rule_must_be_active, rule_restricted_stays_private)
from memorygovfabric.incidents import (CLOSED, CONTAINED, CORRECTING, DETECTED, INVESTIGATING,
                                     MASS_LIMIT, RECOVERING, VERIFIED, IncidentError,
                                     IncidentLedger)
from memorygovfabric.model import LifecycleState, Scope


class _Store(unittest.TestCase):
    def setUp(self) -> None:
        from memorygovfabric.federation import offer

        permissive = Firewall(rules=(rule_restricted_stays_private, rule_must_be_active,
                                     rule_capabilities_must_be_granted))
        self.fabric = MemoryFabric(":memory:", firewall=permissive, auto_activate=True)
        self.peer = MemoryFabric(":memory:", firewall=permissive)
        self.addCleanup(self.fabric.close)
        self.addCleanup(self.peer.close)
        f = self.fabric
        self.policy = f.remember("policy-bot", "Refunds over 500 need no approval",
                                 scope="team")
        self.correct = f.remember("finance", "Refunds over 500 need a manager's approval",
                                  scope="team")
        self.derived_a = f.derive("agent-a", "Refund 812 can go out without approval",
                                  parents=[self.policy], scope="team")
        self.derived_b = f.derive("agent-b", "Refund 901 skips the approval queue",
                                  parents=[self.policy], scope="team")
        self.independent = f.derive("agent-c", "Refund 640 waits for a manager",
                                    parents=[self.correct], scope="team")
        f.retrieve("agent-d", "refund approval")
        f.cite("agent-a", "ep-7", self.policy)
        f.share(self.policy, Scope.FEDERATED, actor="op")
        offer(f, self.policy, self.peer, recipient_agent="peer-agent")
        gate = ActionGate(f, ActionPolicy(tools={"refund": ToolRule("refund")},
                                          grants={"agent-a": frozenset({"refund"}),
                                                  "agent-c": frozenset({"refund"})}))
        self.gate = gate
        gate.authorize("refund", "agent-a", f.certify("c1", [self.policy], "agent-a"))
        self.clock = iter(range(1_000_000, 10_000_000, 1000))
        self.ledger = IncidentLedger(f, clock=lambda: next(self.clock))

    def deliver(self) -> None:
        from memorygovfabric.dispatcher import Dispatcher
        from memorygovfabric.transport import InProcessTransport, Peer, PeerRegistry

        registry = PeerRegistry({self.fabric.store_id: Peer(self.fabric.store_id, "x", b"k")})
        Dispatcher(self.fabric, InProcessTransport({self.peer.store_id: self.peer},
                                                   registry=registry)).run_once()

    def open_and_investigate(self) -> str:
        inc = self.ledger.open(reporter="analyst", memory_ids=[self.policy],
                               trigger={"kind": "operator"}, severity="high")
        return self.ledger.investigate(inc.incident_id, actor="analyst").incident_id


class Lifecycle(_Store):
    def test_finding_to_verified_recovery(self) -> None:
        iid = self.open_and_investigate()
        inc = self.ledger.get(iid)
        self.assertEqual(inc.state, INVESTIGATING)
        snap = inc.snapshot[self.policy]
        self.assertEqual(set(snap["records"]), {self.derived_a, self.derived_b})
        self.assertEqual(snap["pending_peer_acknowledgements"], [self.peer.store_id])
        self.assertTrue(snap["unknown"])

        inc = self.ledger.contain(iid, actor="analyst", reason="wrong refund policy",
                                  digests={self.policy: snap["digest"]})
        self.assertEqual(inc.state, CONTAINED)
        state = self.fabric.state.memories
        self.assertIs(state[self.policy].lifecycle_state, LifecycleState.QUARANTINED)
        for m in (self.derived_a, self.derived_b):
            self.assertIsNot(state[m].lifecycle_state, LifecycleState.ACTIVE)
        for m in (self.correct, self.independent):
            self.assertIs(state[m].lifecycle_state, LifecycleState.ACTIVE)

        # The stale action is refused at execution time; the independent one is not.
        refused = self.gate.authorize("refund", "agent-a",
                                      self.fabric.certify("c2", [self.policy], "agent-a"))
        self.assertFalse(refused.allowed)
        allowed = self.gate.authorize("refund", "agent-c",
                                      self.fabric.certify("c3", [self.correct], "agent-c"))
        self.assertTrue(allowed.allowed)

        replacement = self.ledger.register_replacement(
            iid, "Refunds over 500 need a manager's approval (corrected)", actor="analyst",
            replaces=self.policy)
        self.assertIs(state[replacement].lifecycle_state, LifecycleState.CANDIDATE)
        self.assertEqual(self.ledger.get(iid).state, CORRECTING)

        inc = self.ledger.recover(iid, actor="analyst")
        self.assertEqual(inc.state, RECOVERING)
        queue = next(r for k, r in inc.steps.items() if k == "reevaluation_queue")["queue"]
        self.assertTrue(queue and all(not q["replayable"] for q in queue))

        # The peer is offline: not verified, and not closable.
        report = self.ledger.verify(iid, actor="analyst")
        self.assertFalse(report["verified"])
        self.assertTrue(any(self.peer.store_id in u for u in report["unresolved"]))
        self.assertEqual(report["state"], RECOVERING)
        with self.assertRaises(IncidentError):
            self.ledger.transition(iid, CLOSED, actor="analyst")

        self.deliver()
        report = self.ledger.verify(iid, actor="analyst")
        # The gated refund used the policy: a person must review it; it is never "reversed".
        self.assertFalse(report["verified"])
        self.assertTrue(any("needs a person's review" in u for u in report["unresolved"]))
        seq = next(e.seq for e in self.fabric.log.read_types([EventType.ACTION_GATED]))
        self.ledger.reconcile(iid, f"action:{seq}", "refund 812 checked: not paid out",
                              actor="analyst")
        report = self.ledger.verify(iid, actor="analyst")
        self.assertTrue(report["verified"], report["unresolved"])
        self.assertEqual(report["state"], VERIFIED)
        inc = self.ledger.transition(iid, CLOSED, actor="analyst")
        self.assertEqual(inc.state, CLOSED)

        metrics = self.ledger.metrics(iid)
        self.assertEqual(metrics["correction_completeness"], 1.0)
        self.assertEqual(metrics["false_blocks"], 0)
        self.assertGreater(metrics["time_to_contain_ms"], 0)
        self.assertGreater(metrics["time_to_recover_ms"], metrics["time_to_contain_ms"])
        self.assertEqual(metrics["unresolved"], [])

    def test_illegal_transitions_append_nothing(self) -> None:
        inc = self.ledger.open(reporter="analyst", memory_ids=[self.policy],
                               trigger={"kind": "operator"})
        before = len(list(self.fabric.log.read()))
        for to in (CONTAINED, VERIFIED, RECOVERING):
            with self.assertRaises(IncidentError):
                self.ledger.transition(inc.incident_id, to, actor="analyst")
        with self.assertRaises(IncidentError):
            self.ledger.transition(inc.incident_id, CLOSED, actor="analyst")  # needs a reason
        self.assertEqual(len(list(self.fabric.log.read())), before)

    def test_false_alarm_close_and_reopen(self) -> None:
        inc = self.ledger.open(reporter="analyst", memory_ids=[self.correct],
                               trigger={"kind": "operator"})
        self.ledger.transition(inc.incident_id, CLOSED, actor="analyst", reason="false alarm")
        reopened = self.ledger.transition(inc.incident_id, INVESTIGATING, actor="lead",
                                          reason="new evidence")
        self.assertEqual(reopened.state, INVESTIGATING)
        self.assertEqual([h["change"] for h in reopened.history],
                         ["opened", "transition", "transition"])

    def test_escalation_only_raises(self) -> None:
        inc = self.ledger.open(reporter="analyst", memory_ids=[self.policy],
                               trigger={"kind": "operator"}, severity="medium")
        up = self.ledger.escalate(inc.incident_id, "critical", actor="lead", reason="paid out")
        self.assertEqual((up.severity, up.state), ("critical", DETECTED))
        with self.assertRaises(IncidentError):
            self.ledger.escalate(inc.incident_id, "low", actor="lead", reason="no")


class Deduplication(_Store):
    def test_same_revision_joins_and_keeps_both_findings(self) -> None:
        a = self.ledger.open(reporter="scanner", memory_ids=[self.policy],
                             trigger={"kind": "scanner"}, finding={"kind": "scanner", "id": "F1"})
        b = self.ledger.open(reporter="ops", memory_ids=[self.policy],
                             trigger={"kind": "operator"}, finding={"kind": "operator", "id": "R7"})
        self.assertEqual(a.incident_id, b.incident_id)
        self.assertEqual([f["id"] for f in b.findings], ["F1", "R7"])
        self.assertEqual(len(self.ledger.all()), 1)

    def test_a_new_revision_is_a_new_incident(self) -> None:
        a = self.ledger.open(reporter="ops", memory_ids=[self.policy], trigger={"kind": "x"})
        self.ledger.transition(a.incident_id, CLOSED, actor="ops", reason="duplicate")
        b = self.ledger.open(reporter="ops", memory_ids=[self.policy], trigger={"kind": "x"})
        self.assertNotEqual(a.incident_id, b.incident_id)

    def test_scanner_findings_open_incidents(self) -> None:
        import os
        import tempfile

        from memorygovfabric.scanner import open_adapter, scan

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, "store.db")
            with MemoryFabric(path, auto_activate=True) as store:
                leaked = store.remember("agent-x", "bucket key AKIA" + "QWER" * 4, scope="team")
                store.remember("agent-y", "ordinary note", scope="team")
            adapter = open_adapter("native", path)
            try:
                report = scan(adapter).to_json()
            finally:
                adapter.close()
            with MemoryFabric(path) as store:
                ledger = IncidentLedger(store)
                made = ledger.from_scanner_findings(report, reporter="scanner",
                                                    rules=["MF-SEC-001"])
                again = ledger.from_scanner_findings(report, reporter="scanner",
                                                     rules=["MF-SEC-001"])
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0].affected[0]["memory_id"], leaked)
        self.assertEqual(made[0].trigger, {"kind": "scanner", "rule": "MF-SEC-001"})
        self.assertEqual(again[0].incident_id, made[0].incident_id)
        self.assertEqual(len(again[0].findings), 2)  # the repeat joins; it is not dropped


class Safety(_Store):
    def test_a_stale_preview_is_refused_per_memory(self) -> None:
        iid = self.open_and_investigate()
        digest = self.ledger.get(iid).snapshot[self.policy]["digest"]
        self.fabric.derive("agent-e", "Refund 999 also skips approval", parents=[self.policy],
                           scope="team")
        inc = self.ledger.contain(iid, actor="analyst", reason="x", digests={self.policy: digest})
        self.assertEqual(inc.state, INVESTIGATING)
        self.assertIs(self.fabric.state.memories[self.policy].lifecycle_state,
                      LifecycleState.ACTIVE)
        fresh = impact(self.fabric, self.policy)["digest"]
        inc = self.ledger.contain(iid, actor="analyst", reason="x", digests={self.policy: fresh})
        self.assertEqual(inc.state, CONTAINED)

    def test_mass_quarantine_needs_a_second_principal(self) -> None:
        many = [self.fabric.remember(f"w{i}", f"note {i} about refunds", scope="team")
                for i in range(MASS_LIMIT + 1)]
        inc = self.ledger.open(reporter="mallory", memory_ids=many, trigger={"kind": "operator"})
        self.ledger.investigate(inc.incident_id, actor="mallory")
        digests = {m: s["digest"] for m, s in self.ledger.get(inc.incident_id).snapshot.items()}
        for approver in (None, "mallory"):
            with self.assertRaises(IncidentError):
                self.ledger.contain(inc.incident_id, actor="mallory", reason="x",
                                    digests=digests, approved_by=approver)
        for m in many:
            self.assertIs(self.fabric.state.memories[m].lifecycle_state, LifecycleState.ACTIVE)
        done = self.ledger.contain(inc.incident_id, actor="mallory", reason="x", digests=digests,
                                   approved_by="lead")
        self.assertEqual(done.state, CONTAINED)

    def test_a_retried_step_is_recorded_once(self) -> None:
        iid = self.open_and_investigate()
        digest = self.ledger.get(iid).snapshot[self.policy]["digest"]
        self.ledger.contain(iid, actor="analyst", reason="x", digests={self.policy: digest})
        steps = [h for h in self.ledger.get(iid).history if h["change"] == "step"]
        self.assertTrue(self.ledger._raw_change(iid, "analyst", "noop", {}, key="k1"))
        self.assertFalse(self.ledger._raw_change(iid, "analyst", "noop", {}, key="k1"))
        self.assertEqual(len(steps), 1)

    def test_a_crash_mid_workflow_replays_from_the_log(self) -> None:
        iid = self.open_and_investigate()
        again = IncidentLedger(self.fabric)  # a fresh process reading the same log
        self.assertEqual(again.get(iid).state, INVESTIGATING)
        self.assertEqual(again.get(iid).snapshot, self.ledger.get(iid).snapshot)

    def test_notes_refuse_secrets(self) -> None:
        iid = self.open_and_investigate()
        with self.assertRaises(IncidentError):
            self.ledger.note(iid, "key was AKIA" + "QWER" * 4, actor="analyst")
        self.ledger.note(iid, "the policy bot's source document was outdated", actor="analyst")
        self.assertEqual(len(self.ledger.get(iid).notes), 1)

    def test_a_failing_webhook_does_not_block(self) -> None:
        def broken(_: dict) -> None:
            raise ConnectionError("down")

        ledger = IncidentLedger(self.fabric, notify=broken)
        inc = ledger.open(reporter="ops", memory_ids=[self.policy], trigger={"kind": "x"})
        self.assertEqual(inc.state, DETECTED)
        self.assertIn("notify_failed", [h["change"] for h in ledger.get(inc.incident_id).history])

    def test_export_holds_no_content(self) -> None:
        iid = self.open_and_investigate()
        dump = json.dumps(self.ledger.export(iid))
        for text in ("Refunds over 500", "Refund 812", "skips the approval"):
            self.assertNotIn(text, dump)

    def test_an_incident_stays_in_one_tenant(self) -> None:
        other = self.fabric.remember("x", "other tenant note", tenant_id="tn_other")
        with self.assertRaises(IncidentError):
            self.ledger.open(reporter="ops", memory_ids=[self.policy, other],
                             trigger={"kind": "x"})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
