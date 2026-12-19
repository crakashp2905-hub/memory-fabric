"""The protected-action contract across time and restarts (CP02-05).

The neighbouring suites cover a grant's binding fields, expiry, revocation and
single use (`test_authority.py::ExactActionGrants`), approval binding and
idempotency keys (`test_action_fence_typed.py`) and an effect whose outcome was
lost (`test_action_crash_typed.py`). This file adds what happens between
recall and execution, and across a process restart, which an in-memory store
cannot show: the log, not the caller, is what a reopened gate believes.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import (ALREADY_EXECUTED, ALLOWED, EXECUTED, GRANT_REPLAYED,
                                         REFUSED, ActionGate, ActionPolicy, ActionRequest,
                                         Approval, ToolRule, binding_digest)
from memorygovfabric.certificates import EVIDENCE_VERSION_MOVED, EVIDENCE_WITHDRAWN


def gate(fabric: MemoryFabric, **rule: object) -> ActionGate:
    return ActionGate(fabric, ActionPolicy(
        tools={"open_valve": ToolRule("open_valve", **rule)},  # type: ignore[arg-type]
        grants={"ops": frozenset({"open_valve"})}, approvers=frozenset({"lead"})))


REQ = ActionRequest("valve-7", {"bar": 3})


class EvidenceChangesBetweenRecallAndExecution(unittest.TestCase):
    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.m = self.f.remember("ana", "Valve 7 is safe below 4 bar.", scope="team")
        self.cert = self.f.certify("open-7", [self.m], "ops")
        self.g = gate(self.f, requires_grant=True)
        self.ran: list[str] = []

    def test_a_corrected_premise_voids_an_issued_grant(self) -> None:
        grant = self.g.issue_grant("open_valve", "ops", issuer="host", certificate=self.cert,
                                   request=REQ)
        self.f.revise(self.m, "Valve 7 is safe below 2 bar.", agent_id="ana", reason="new rating")
        out = self.g.execute("open_valve", "ops", self.ran.append, self.cert, key="k1",
                             request=REQ, grant=grant)
        self.assertEqual(out.outcome, REFUSED)
        self.assertIn(EVIDENCE_VERSION_MOVED, out.decision.reason_codes)  # type: ignore[union-attr]
        self.assertEqual(self.ran, [])

    def test_a_withdrawn_premise_voids_an_issued_grant(self) -> None:
        grant = self.g.issue_grant("open_valve", "ops", issuer="host", certificate=self.cert,
                                   request=REQ)
        self.f.quarantine(self.m, reason="wrong", actor="op")
        out = self.g.execute("open_valve", "ops", self.ran.append, self.cert, key="k1",
                             request=REQ, grant=grant)
        self.assertEqual(out.outcome, REFUSED)
        self.assertIn(EVIDENCE_WITHDRAWN, out.decision.reason_codes)  # type: ignore[union-attr]
        self.assertEqual(self.ran, [])

    def test_a_new_certificate_needs_a_new_grant(self) -> None:
        grant = self.g.issue_grant("open_valve", "ops", issuer="host", certificate=self.cert,
                                   request=REQ)
        self.f.revise(self.m, "Valve 7 is safe below 2 bar.", agent_id="ana", reason="new rating")
        fresh = self.f.certify("open-7", [self.m], "ops")
        out = self.g.execute("open_valve", "ops", self.ran.append, fresh, key="k2",
                             request=REQ, grant=grant)
        self.assertEqual(out.outcome, REFUSED)
        self.assertEqual(self.ran, [])


class ApprovalScope(unittest.TestCase):
    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.cert = self.f.certify("open-7", [self.f.remember("ana", "Valve 7 is safe below 4 bar.",
                                                              scope="team")], "ops")
        self.g = gate(self.f, requires_human_approval=True)
        self.ran: list[str] = []

    def approval(self, approver: str = "lead", tenant: str | None = None,
                 request: ActionRequest = REQ) -> Approval:
        return Approval(approver, self.cert.digest(),
                        binding=binding_digest("open_valve", "ops", tenant, request, self.cert),
                        expires_ms=self.f.now() + 60_000)

    def test_an_approval_covers_exactly_one_request(self) -> None:
        other = ActionRequest("valve-7", {"bar": 3.5})
        out = self.g.execute("open_valve", "ops", self.ran.append, self.cert, key="k1",
                             request=other, approval=self.approval())
        self.assertEqual(out.outcome, REFUSED)
        self.assertEqual(self.ran, [])

    def test_an_approval_for_another_tenant_does_not_transfer(self) -> None:
        out = self.g.execute("open_valve", "ops", self.ran.append, self.cert, key="k1",
                             request=REQ, approval=self.approval(tenant="tenant-2"))
        self.assertEqual(out.outcome, REFUSED)
        self.assertEqual(self.ran, [])

    def test_only_a_listed_approver_counts(self) -> None:
        out = self.g.execute("open_valve", "ops", self.ran.append, self.cert, key="k1",
                             request=REQ, approval=self.approval(approver="ops"))
        self.assertEqual(out.outcome, REFUSED)
        out = self.g.execute("open_valve", "ops", self.ran.append, self.cert, key="k2",
                             request=REQ, approval=self.approval())
        self.assertEqual(out.outcome, EXECUTED)
        self.assertEqual(self.ran, ["k2"])


    def test_the_actor_cannot_approve_its_own_action(self) -> None:
        g = ActionGate(self.f, ActionPolicy(
            tools={"open_valve": ToolRule("open_valve", requires_human_approval=True)},
            grants={"ops": frozenset({"open_valve"})}, approvers=frozenset({"ops", "lead"})))
        out = g.execute("open_valve", "ops", self.ran.append, self.cert, key="k1",
                        request=REQ, approval=self.approval(approver="ops"))
        self.assertEqual(out.outcome, REFUSED)
        self.assertEqual(self.ran, [])


class AcrossARestart(unittest.TestCase):
    """A reopened store keeps grant use, grant expiry and idempotency from its log."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "store.db")

    def open(self) -> tuple[MemoryFabric, ActionGate]:
        f = MemoryFabric(self.path, auto_activate=True)
        self.addCleanup(f.close)
        return f, gate(f, requires_grant=True)

    def test_a_used_grant_cannot_be_replayed_after_a_restart(self) -> None:
        f, g = self.open()
        cert = f.certify("open-7", [f.remember("ana", "Valve 7 is safe below 4 bar.",
                                               scope="team")], "ops")
        grant = g.issue_grant("open_valve", "ops", issuer="host", certificate=cert, request=REQ)
        self.assertEqual(g.authorize("open_valve", "ops", cert, request=REQ,
                                     grant=grant).reason_code, ALLOWED)
        f.close()
        f2, g2 = self.open()
        self.assertEqual(g2.authorize("open_valve", "ops", cert, request=REQ,
                                      grant=grant).reason_code, GRANT_REPLAYED)

    def test_an_unused_grant_survives_a_restart_and_works_once(self) -> None:
        f, g = self.open()
        cert = f.certify("open-7", [f.remember("ana", "Valve 7 is safe below 4 bar.",
                                               scope="team")], "ops")
        grant = g.issue_grant("open_valve", "ops", issuer="host", certificate=cert, request=REQ)
        f.close()
        f2, g2 = self.open()
        self.assertEqual(g2.authorize("open_valve", "ops", cert, request=REQ,
                                      grant=grant).reason_code, ALLOWED)
        self.assertEqual(g2.authorize("open_valve", "ops", cert, request=REQ,
                                      grant=grant).reason_code, GRANT_REPLAYED)

    def test_an_executed_key_is_not_run_again_after_a_restart(self) -> None:
        f = MemoryFabric(self.path, auto_activate=True)
        g = gate(f)
        cert = f.certify("open-7", [f.remember("ana", "Valve 7 is safe below 4 bar.",
                                               scope="team")], "ops")
        ran: list[str] = []
        self.assertEqual(g.execute("open_valve", "ops", ran.append, cert, key="k1",
                                   request=REQ).outcome, EXECUTED)
        f.close()
        f2 = MemoryFabric(self.path, auto_activate=True)
        self.addCleanup(f2.close)
        again = gate(f2).execute("open_valve", "ops", ran.append, cert, key="k1", request=REQ)
        self.assertEqual(again.outcome, ALREADY_EXECUTED)
        self.assertEqual(ran, ["k1"])


if __name__ == "__main__":
    unittest.main()
