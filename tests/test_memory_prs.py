"""Memory pull requests: review, separation of duties, stale approvals, conflicts, revert."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from memorygovfabric import MemoryFabric
from memorygovfabric import memory_prs as prs
from memorygovfabric.branching import Branches
from memorygovfabric.cli import main
from memorygovfabric.context_receipt import build_context
from memorygovfabric.identity import DEFAULT_TENANT
from memorygovfabric.memory_prs import ProposalLedger, ProposalRefused

OLD = "Pump P-4 runs at 30 bar."
NEW = "Pump P-4 runs at 25 bar."


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.f = MemoryFabric(str(Path(self.dir.name) / "s.db"), auto_activate=True)
        self.addCleanup(self.f.close)
        self.m = self.f.remember("ana", OLD, scope="team")
        self.b = Branches(self.f)
        self.b.create("fix-p4", owner="ana", members=("bo",), reviewers=("rev1", "rev2", "bo"))
        with self.b.commit("fix-p4", "ana", "new rating") as c:
            self.cand = c.revise(self.m, NEW)
        self.events: list[dict] = []
        self.L = ProposalLedger(self.f, Path(self.dir.name) / "prs.db",
                                notify=self.events.append)
        self.addCleanup(self.L.close)
        self.p = self.L.open("fix-p4", "ana", "Correct P-4 rating", evidence=[self.m])

    def code(self, fn, *a, **k) -> str:  # type: ignore[no-untyped-def]
        with self.assertRaises(ProposalRefused) as cm:
            fn(*a, **k)
        return cm.exception.code

    def retrieve(self, agent: str = "ops") -> list[str]:
        return [m.content for m in self.f.retrieve(agent, "pump P-4 bar", k=10)]


class BeforeApproval(Base):
    def test_a_proposal_cannot_influence_retrieval_or_actions_until_merged(self) -> None:
        self.assertIn(OLD, self.retrieve())
        self.assertNotIn(NEW, self.retrieve())
        use = self.f.use(self.cand, agent_id="ops", audit=False)
        self.assertFalse(use.usable)
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.assertNotIn(NEW, self.retrieve())  # approval alone changes nothing

    def test_the_view_shows_diff_preview_authority_affected_decisions_and_blockers(self) -> None:
        build_context(self.f, "ops", "pump P-4 bar")
        v = self.L.view(self.p.proposal_id, "rev1")
        self.assertEqual(v["diff"][0]["op"], "revise")
        self.assertEqual(v["preview"]["changes"][0]["class"], "compatible")
        self.assertIn(self.cand, v["authority"])
        self.assertEqual(v["affected_decisions"][0]["memories"], [self.m])
        self.assertEqual(v["blocking"][0]["code"], prs.NOT_ENOUGH_APPROVALS)
        self.assertNotIn(NEW, json.dumps(v))
        self.assertEqual(self.code(self.L.view, self.p.proposal_id, "stranger"), prs.NOT_PERMITTED)


class SeparationOfDuties(Base):
    def test_the_proposer_and_commit_authors_cannot_approve(self) -> None:
        self.assertEqual(self.code(self.L.review, self.p.proposal_id, "ana", "approve"),
                         prs.NOT_REVIEWER)
        with self.b.commit("fix-p4", "bo", "note") as c:
            c.add("Pump P-4 was inspected on Monday.")
        self.assertEqual(self.code(self.L.review, self.p.proposal_id, "bo", "approve"),
                         prs.SELF_APPROVAL)

    def test_unauthorised_reviewers_and_mergers_are_refused(self) -> None:
        self.assertEqual(self.code(self.L.review, self.p.proposal_id, "mallory", "approve"),
                         prs.NOT_REVIEWER)
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.assertEqual(self.code(self.L.merge, self.p.proposal_id, "mallory", "k1"),
                         prs.NOT_PERMITTED)

    def test_a_branch_without_independent_reviewers_cannot_be_proposed(self) -> None:
        self.b.create("solo", owner="ana", reviewers=("ana",))
        with self.b.commit("solo", "ana", "x") as c:
            c.add("Pump P-9 runs at 10 bar.")
        self.assertEqual(self.code(self.L.open, "solo", "ana", "solo change"), prs.NOT_PERMITTED)


class Merge(Base):
    def test_an_approved_proposal_merges_through_the_normal_write_path_once(self) -> None:
        self.L.review(self.p.proposal_id, "rev1", "approve", "matches the datasheet")
        out = self.L.merge(self.p.proposal_id, "rev1", "k1")
        self.assertEqual(out["approvers"], ["rev1"])
        self.assertIn(NEW, self.retrieve())
        self.assertNotIn(OLD, self.retrieve())
        self.assertEqual(self.f.get(self.m).version, 2)
        again = self.L.merge(self.p.proposal_id, "rev1", "k1")
        self.assertTrue(again["replayed"])
        self.assertEqual(self.f.get(self.m).version, 2)
        self.assertEqual(self.code(self.L.merge, self.p.proposal_id, "rev1", "k2"), prs.NOT_OPEN)

    def test_a_merge_the_registry_did_not_record_is_recovered_not_repeated(self) -> None:
        self.L.review(self.p.proposal_id, "rev1", "approve")
        real = self.L._append

        def crash(pid, kind, actor, body):  # type: ignore[no-untyped-def]
            if kind == "merged":
                raise OSError("registry disk full")
            return real(pid, kind, actor, body)

        self.L._append = crash  # type: ignore[method-assign]
        with self.assertRaises(OSError):
            self.L.merge(self.p.proposal_id, "rev1", "k1")
        self.L._append = real  # type: ignore[method-assign]
        self.assertEqual(self.f.get(self.m).version, 2)  # the store committed
        out = self.L.merge(self.p.proposal_id, "rev1", "k1")
        self.assertTrue(out["replayed"])
        self.assertEqual(self.f.get(self.m).version, 2)
        self.assertEqual(self.L.get(self.p.proposal_id).state, prs.MERGED)

    def test_two_approvals_when_two_are_required(self) -> None:
        p = self.L.open("fix-p4", "ana", "needs two", required_approvals=2)
        self.L.review(p.proposal_id, "rev1", "approve")
        self.assertEqual(self.code(self.L.merge, p.proposal_id, "rev1", "k"),
                         prs.NOT_ENOUGH_APPROVALS)
        self.L.review(p.proposal_id, "rev2", "approve")
        self.L.merge(p.proposal_id, "rev2", "k")

    def test_an_approval_goes_stale_when_the_branch_moves(self) -> None:
        self.L.review(self.p.proposal_id, "rev1", "approve")
        with self.b.commit("fix-p4", "ana", "more") as c:
            c.add("Pump P-4 seal replaced.")
        self.assertEqual(self.code(self.L.merge, self.p.proposal_id, "rev1", "k"),
                         prs.STALE_APPROVAL)
        self.assertNotIn(NEW, self.retrieve())
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.L.merge(self.p.proposal_id, "rev1", "k")

    def test_a_main_change_makes_a_conflict_that_needs_explicit_resolution(self) -> None:
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.f.revise(self.m, "Pump P-4 runs at 28 bar.", agent_id="cy", reason="field reading")
        v = self.L.view(self.p.proposal_id, "rev1")
        codes = {b["code"] for b in v["blocking"]}
        self.assertIn(prs.UNRESOLVED_CONFLICT, codes)
        self.assertEqual(self.code(self.L.merge, self.p.proposal_id, "rev1", "k"),
                         prs.UNRESOLVED_CONFLICT)
        self.L.resolve(self.p.proposal_id, "rev2", {0: "take_branch"})
        # The resolution changed what an approval signs: rev1's approval is stale.
        self.assertEqual(self.code(self.L.merge, self.p.proposal_id, "rev1", "k"),
                         prs.STALE_APPROVAL)
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.L.merge(self.p.proposal_id, "rev1", "k")
        self.assertEqual(self.f.get(self.m).content, NEW)

    def test_keep_main_applies_nothing_for_that_change(self) -> None:
        self.f.revise(self.m, "Pump P-4 runs at 28 bar.", agent_id="cy", reason="field reading")
        self.L.resolve(self.p.proposal_id, "rev2", {0: "keep_main"})
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.L.merge(self.p.proposal_id, "rev1", "k")
        self.assertEqual(self.f.get(self.m).content, "Pump P-4 runs at 28 bar.")

    def test_a_withdrawn_target_blocks_the_merge(self) -> None:
        self.f.quarantine(self.m, reason="wrong", actor="op")
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.assertEqual(self.code(self.L.merge, self.p.proposal_id, "rev1", "k"),
                         prs.GOVERNANCE_BLOCK)

    def test_an_erased_dependency_blocks_the_merge(self) -> None:
        self.f.erase_content(self.cand, reason="subject request", actor="dpo")
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.assertIn(self.code(self.L.merge, self.p.proposal_id, "rev1", "k"),
                      {prs.GOVERNANCE_BLOCK, prs.STALE_APPROVAL})
        self.assertEqual(self.f.get(self.m).version, 1)

    def test_concurrent_proposals_touching_one_memory_cannot_both_merge_blind(self) -> None:
        self.b.create("fix-p4b", owner="cy", reviewers=("rev1", "rev2"))
        with self.b.commit("fix-p4b", "cy", "other rating") as c:
            c.revise(self.m, "Pump P-4 runs at 22 bar.")
        q = self.L.open("fix-p4b", "cy", "Other rating")
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.L.review(q.proposal_id, "rev2", "approve")
        results: list[str] = []

        def go(pid: str, who: str) -> None:
            try:
                self.L.merge(pid, who, f"k-{pid}")
                results.append("merged")
            except ProposalRefused as exc:
                results.append(exc.code)

        # Each merge runs under the store's write transaction; the ledger connection is shared,
        # so run them one after the other in threads to model two requests.
        for pid, who in ((self.p.proposal_id, "rev1"), (q.proposal_id, "rev2")):
            t = threading.Thread(target=go, args=(pid, who))
            t.start()
            t.join()
        self.assertEqual(results[0], "merged")
        self.assertIn(results[1], {prs.UNRESOLVED_CONFLICT, prs.STALE_APPROVAL})
        self.assertEqual(self.f.get(self.m).content, NEW)


class Lifecycle(Base):
    def test_rejection_comments_and_requested_changes_are_recorded(self) -> None:
        self.L.review(self.p.proposal_id, "bo", "comment", "why 25?")
        self.L.review(self.p.proposal_id, "rev1", "request_changes", "cite the datasheet")
        self.assertEqual(self.L.view(self.p.proposal_id, "rev1")["blocking"][0]["code"],
                         prs.CHANGES_REQUESTED)
        self.L.review(self.p.proposal_id, "rev2", "reject", "no evidence")
        p = self.L.get(self.p.proposal_id)
        self.assertEqual(p.state, prs.REJECTED)
        self.assertEqual([r["verdict"] for r in p.reviews],
                         ["comment", "request_changes", "reject"])
        self.assertEqual(self.code(self.L.review, self.p.proposal_id, "rev1", "approve"),
                         prs.NOT_OPEN)
        self.assertEqual([e["event"] for e in self.events][-1], "rejected")

    def test_expiry(self) -> None:
        now = [1_000]
        L = ProposalLedger(self.f, Path(self.dir.name) / "prs2.db", clock=lambda: now[0])
        self.addCleanup(L.close)
        p = L.open("fix-p4", "ana", "expiring", ttl_ms=10)
        now[0] = 2_000
        self.assertEqual(L.get(p.proposal_id).state, prs.EXPIRED)
        self.assertEqual(self.code(L.review, p.proposal_id, "rev1", "approve"),
                         prs.PROPOSAL_EXPIRED)

    def test_revert_compensates_with_new_events_and_history_stays(self) -> None:
        self.L.review(self.p.proposal_id, "rev1", "approve")
        self.L.merge(self.p.proposal_id, "rev1", "k")
        head = self.f.log.head_seq
        self.assertEqual(self.code(self.L.revert, self.p.proposal_id, "ana", "bad"),
                         prs.NOT_PERMITTED)
        out = self.L.revert(self.p.proposal_id, "rev2", "datasheet was for P-5")
        self.assertEqual(out["revised_back"], [self.m])
        self.assertEqual(self.f.get(self.m).content, OLD)
        self.assertEqual(self.f.get(self.m).version, 3)
        self.assertGreater(self.f.log.head_seq, head)
        kinds = [h["kind"] for h in self.L.get(self.p.proposal_id).history]
        self.assertEqual(kinds, ["opened", "reviewed", "merged", "reverted"])
        self.assertTrue(self.L.verify_chain())

    def test_the_record_chain_detects_tampering_and_holds_no_content(self) -> None:
        self.L.review(self.p.proposal_id, "rev1", "approve", "ok")
        dump = "\n".join(r[0] for r in self.L._db.execute("SELECT body FROM pr_records"))
        self.assertNotIn(NEW, dump)
        self.L._db.execute("UPDATE pr_records SET body = ? WHERE kind = 'reviewed'",
                           (json.dumps({"verdict": "approve", "comment": "forged"}),))
        self.assertFalse(self.L.verify_chain())

    def test_another_tenant_cannot_see_the_proposal(self) -> None:
        self.assertEqual(self.code(self.L.get, self.p.proposal_id, "tn_other"),
                         prs.UNKNOWN_PROPOSAL)
        self.assertEqual(self.L.proposals("tn_other"), [])


class CommandLine(unittest.TestCase):
    def test_open_review_merge_from_the_command_line(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "s.db")
            f = MemoryFabric(db, auto_activate=True)
            m = f.remember("ana", OLD, scope="team")
            b = Branches(f)
            b.create("fix-p4", owner="ana", reviewers=("rev1",))
            with b.commit("fix-p4", "ana", "new rating") as c:
                c.revise(m, NEW)
            f.close()

            def run(*argv: str) -> tuple[int, dict]:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = main(["--db", db, "pr", *argv, "--registry", str(Path(d) / "p.db")])
                text = buf.getvalue()
                return code, (json.loads(text) if text.strip().startswith(("{", "[")) else {})

            code, out = run("open", "fix-p4", "--actor", "ana", "--title", "fix")
            self.assertEqual(code, 0)
            pid = out["proposal_id"]
            code, out = run("review", pid, "--actor", "ana", "--verdict", "approve")
            self.assertEqual((code, out["refused"]["code"]), (2, prs.NOT_REVIEWER))
            code, _ = run("review", pid, "--actor", "rev1", "--verdict", "approve")
            self.assertEqual(code, 0)
            code, out = run("merge", pid, "--actor", "rev1", "--key", "k1")
            self.assertEqual(code, 0)
            code, out = run("list")
            self.assertEqual(out[0]["state"], prs.MERGED)
            g = MemoryFabric(db)
            try:
                self.assertEqual(g.get(m).content, NEW)
            finally:
                g.close()
            self.assertEqual(DEFAULT_TENANT, "tn_default")


if __name__ == "__main__":
    unittest.main()
