"""Opt-in CDM API preserves normal MemoryGovFabric behavior and boundaries."""

from __future__ import annotations

import unittest
import json

from memorygovfabric import MemoryFabric
from memorygovfabric_labs.causal_replay.api import CausalReplayAPI
from memorygovfabric.service import MemoryService
from memorygovfabric_labs.causal_replay.types import CDMError, Unauthorized
from memorygovfabric_labs.causal_replay.certificates import issue, verify
from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
from memorygovfabric.sdk import agent, operator
from memorygovfabric.adapters.mcp import McpServer


class TestFacade(unittest.TestCase):
    def test_empty_fabric_and_default_api_are_unchanged(self):
        fabric = MemoryFabric(":memory:")
        self.addCleanup(fabric.close)
        head = fabric.log.head_seq
        self.assertEqual(head, 1)  # the store's initialization event
        with self.assertRaises(ValueError):
            CausalReplayAPI(fabric, object())
        self.assertEqual(fabric.log.head_seq, head)

    def test_bounded_capture_and_correction_report(self):
        fabric = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(fabric.close)
        fabric.principals.register("alice", b"test-only-key")
        service = MemoryService(fabric)
        client = service.session(service.issue("alice"))
        mid = client.remember("Pump P14 was inspected and is working.")
        api = CausalReplayAPI(fabric, client)
        receipt = api.capture([mid], known_at=fabric.log.head_seq)
        self.assertTrue(receipt.archival_only)
        report = api.correction_impact(mid)
        self.assertIn("influence", report)
        self.assertIn("dependence", report)
        self.assertTrue(report["review_only"])
        self.assertFalse(report["authority_changed"])
        self.assertIn("review_candidates", report)
        self.assertIn("not a replayed choice effect", report["interpretation"])
        dispatched = api.dispatch("capture", {"evidence_ids": [mid],
                                               "known_at": fabric.log.head_seq})
        self.assertTrue(dispatched["archival_only"])
        with self.assertRaises(ValueError):
            api.dispatch("remember", {"content": "mutate"})
        with self.assertRaises(ValueError):
            api.dispatch("capture", {"evidence_ids": [mid],
                                      "known_at": fabric.log.head_seq,
                                      "extra": "unbounded"})

    def test_correction_report_is_tenant_scoped_and_rechecks_session(self):
        fabric = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(fabric.close)
        service = MemoryService(fabric)
        service.register_agent("alice", b"alice-key", tenant_id="tenant-a")
        alice = service.session(service.issue("alice"))
        own = alice.remember("own pump evidence")
        service.register_agent("bob", b"bob-key", tenant_id="tenant-b")
        bob = service.session(service.issue("bob"))
        private_id = bob.remember("private turbine evidence")
        report = CausalReplayAPI(fabric, alice).correction_impact(own)
        self.assertNotIn(private_id, repr(report))
        service.revoke(alice.credential)
        with self.assertRaises(Unauthorized):
            CausalReplayAPI(fabric, alice).correction_impact(own)

    def test_correction_report_redacts_private_descendant_lineage(self):
        fabric = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(fabric.close)
        service = MemoryService(fabric)
        service.register_agent("alice", b"alice-key", tenant_id="tenant-a")
        service.register_agent("bob", b"bob-key", tenant_id="tenant-a")
        alice = service.session(service.issue("alice"))
        bob = service.session(service.issue("bob"))
        source = alice.remember("shared source memory", scope="team")
        private_child = bob.derive("private derived conclusion", [source], scope="private")
        private_grandchild = bob.derive("private downstream conclusion", [private_child],
                                        scope="private")
        report = CausalReplayAPI(fabric, alice).correction_impact(source)
        rendered = repr(report)
        self.assertNotIn(private_child, rendered)
        self.assertNotIn(private_grandchild, rendered)
        self.assertEqual(report["influence"]["potentially_contaminated"]["memories"], [])
        self.assertEqual(report["dependence"]["reach"], [source])

    def test_bad_budget_refuses(self):
        fabric = MemoryFabric(":memory:")
        self.addCleanup(fabric.close)
        from memorygovfabric_labs.causal_replay.types import ReplayContext
        with self.assertRaises(ValueError):
            ReplayContext(0, max_events=0)

    def test_dispatch_malformed_and_authorization_refusal_matrix(self):
        fabric = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(fabric.close)
        service = MemoryService(fabric)
        service.register_agent("alice", b"alice-key", tenant_id="tenant-a")
        alice = service.session(service.issue("alice"))
        memory_id = alice.remember("visible evidence")
        api = CausalReplayAPI(fabric, alice)

        malformed = (
            ("unknown", {}),
            ("capture", []),
            ("capture", {"evidence_ids": "not-a-list", "known_at": 1}),
            ("capture", {"evidence_ids": [1], "known_at": 1}),
            ("capture", {"evidence_ids": ["x"], "known_at": True}),
            ("capture", {"evidence_ids": ["x"], "known_at": 1,
                          "valid_at": "now"}),
            ("capture", {"evidence_ids": ["x"], "known_at": 1,
                          "max_events": True}),
            ("capture", {"evidence_ids": ["x"], "known_at": 1,
                          "unexpected": 1}),
            ("correction_impact", {}),
            ("correction_impact", {"memory_id": memory_id, "extra": 1}),
            ("correction_impact", {"memory_id": 7}),
        )
        for operation, request in malformed:
            with self.subTest(operation=operation, request=request), \
                    self.assertRaises(CDMError):
                api.dispatch(operation, request)

        service.revoke(alice.credential)
        for operation, request in (
                ("capture", {"evidence_ids": [memory_id], "known_at": fabric.log.head_seq}),
                ("correction_impact", {"memory_id": memory_id})):
            with self.subTest(revoked_operation=operation), self.assertRaises(Unauthorized):
                api.dispatch(operation, request)

    def test_existing_sdk_mcp_audit_retraction_and_action_fence_stay_separate(self):
        fabric = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(fabric.close)
        ops = operator(fabric, "operator")
        client = agent(fabric, "agent-a")
        memory_id = client.remember("valve is safe below threshold")
        mcp = McpServer(agent(fabric, "agent-mcp"), fabric)
        self.assertEqual(mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "ping"})[
                         "result"], {})
        self.assertTrue(ops.audit_trail(memory_id))
        receipt = issue(capture_digest="a" * 64, intervention_digest="b" * 64,
            factual_fingerprint="c" * 64, counterfactual_fingerprint="d" * 64,
            updater_id="up-v1", policy_id="pol-v1", status="EXACT",
            factual_proposal="monitor", counterfactual_proposal="investigate", complete=True)
        gate = ActionGate(fabric, ActionPolicy(
            tools={"open_valve": ToolRule("open_valve")},
            grants={"agent-a": frozenset({"open_valve"})}))
        result = gate.authorize("open_valve", "agent-a", certificate=receipt)
        self.assertFalse(result.allowed)
        self.assertIn("malformed_certificate", result.reason_codes)
        self.assertFalse(receipt.action_entitlement)
        self.assertIn("physical_world_not_verified", receipt.limitations)
        self.assertTrue(verify(receipt.to_json()))
        tampered = json.loads(receipt.to_json())
        tampered["limitations"] = ["no_action_entitlement"]
        self.assertFalse(verify(tampered))


if __name__ == "__main__":
    unittest.main()
