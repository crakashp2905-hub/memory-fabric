"""Decision time machine: reconstruct, compare, counterfactual, export, timeline."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from memorygovfabric import MemoryFabric
from memorygovfabric import time_machine as tm
from memorygovfabric.actions import ActionGate, ActionPolicy, ActionRequest, ToolRule
from memorygovfabric.cli import main
from memorygovfabric.context_receipt import build_context
from memorygovfabric.events import Event
from memorygovfabric.identity import DEFAULT_TENANT

TEXT = "Valve 7 is safe below 4 bar."
REQ = ActionRequest("valve-7", {"bar": 3})


def gate(fabric: MemoryFabric) -> ActionGate:
    return ActionGate(fabric, ActionPolicy(
        tools={"open_valve": ToolRule("open_valve")},
        grants={"ops": frozenset({"open_valve"})}, approvers=frozenset({"lead"})))


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.m = self.f.remember("ana", TEXT, scope="team")
        self.other = self.f.remember("ana", "Valve 9 is not in service.", scope="team")
        self.bundle = build_context(self.f, "ops", "valve 7 safe pressure")
        self.receipt = self.bundle.receipt["receipt_id"]
        self.cert = self.f.certify("open-7", [self.m], "ops")
        self.ran: list[str] = []
        self.out = gate(self.f).execute("open_valve", "ops", self.ran.append, self.cert,
                                        key="k1", request=REQ)
        self.action = tm.decisions(self.f, DEFAULT_TENANT)[-1].ref


class Reconstruct(Base):
    def test_a_context_decision_reconstructs_its_exposed_evidence_and_omissions(self) -> None:
        r = tm.reconstruct(self.f, self.receipt, tenant_id=DEFAULT_TENANT)
        self.assertEqual(r["decision"]["kind"], "context")
        exposed = {e["memory_id"]: e for e in r["exposed"]}
        self.assertIn(self.m, exposed)
        self.assertEqual(exposed[self.m]["version"], 1)
        self.assertEqual(exposed[self.m]["replay"], "OK")
        self.assertEqual(r["replay"]["status"], tm.REPLAYABLE)
        self.assertEqual(r["policy_id"], self.bundle.receipt["policy_id"])
        self.assertIsInstance(r["omitted"], list)
        self.assertIn(self.other, {a["memory_id"] for a in r["available"]})
        self.assertIn("model_reasoning", r["unknown"])

    def test_an_action_decision_carries_authorization_and_outcome(self) -> None:
        r = tm.reconstruct(self.f, self.action, tenant_id=DEFAULT_TENANT)
        self.assertEqual(r["decision"]["kind"], "action")
        self.assertTrue(r["authorization"]["allowed"])
        self.assertEqual(r["authorization"]["tool"], "open_valve")
        self.assertEqual([e["memory_id"] for e in r["exposed"]], [self.m])
        self.assertEqual(r["outcome"]["status"], "recorded")
        self.assertEqual(len(self.ran), 1)

    def test_identical_log_gives_identical_input_digest(self) -> None:
        a = tm.reconstruct(self.f, self.receipt, tenant_id=DEFAULT_TENANT)
        b = tm.reconstruct(self.f, self.receipt, tenant_id=DEFAULT_TENANT)
        self.assertEqual(a["replay"]["input_digest"], b["replay"]["input_digest"])

    def test_reconstruction_never_contains_content_and_never_writes(self) -> None:
        head = self.f.log.head_seq
        r = tm.reconstruct(self.f, self.receipt, tenant_id=DEFAULT_TENANT)
        self.assertNotIn(TEXT, json.dumps(r))
        self.assertEqual(self.f.log.head_seq, head)

    def test_another_tenant_cannot_see_that_the_decision_exists(self) -> None:
        with self.assertRaises(tm.DecisionNotFound):
            tm.reconstruct(self.f, self.receipt, tenant_id="acme")
        with self.assertRaises(tm.DecisionNotFound):
            tm.reconstruct(self.f, "ctx_nonexistent", tenant_id=DEFAULT_TENANT)
        self.assertEqual(tm.decisions(self.f, "acme"), [])


class AfterChanges(Base):
    def test_a_correction_after_the_decision_does_not_change_what_was_exposed(self) -> None:
        self.f.revise(self.m, "Valve 7 is safe below 2 bar.", agent_id="ana", reason="new rating")
        r = tm.reconstruct(self.f, self.receipt, tenant_id=DEFAULT_TENANT)
        e = next(x for x in r["exposed"] if x["memory_id"] == self.m)
        self.assertEqual(e["version"], 1)
        self.assertEqual(r["replay"]["status"], tm.REPLAYABLE)
        c = tm.compare(self.f, self.receipt, tenant_id=DEFAULT_TENANT)
        row = next(x for x in c["evidence"] if x["memory_id"] == self.m)
        self.assertIn("revised v1 -> v2", row["changed"])
        self.assertTrue(any(d["memory_id"] == self.m and d["type"] == "MemoryVersioned"
                            for d in c["dependency_changes"]))

    def test_a_withdrawal_after_the_decision_is_named_and_the_counterfactual_withholds(self) -> None:
        self.f.quarantine(self.m, reason="wrong", actor="op")
        c = tm.compare(self.f, self.action, tenant_id=DEFAULT_TENANT, current_policy_id="other")
        row = next(x for x in c["evidence"] if x["memory_id"] == self.m)
        self.assertTrue(any("quarantined" in x for x in row["changed"]))
        self.assertTrue(c["policy"]["changed"])
        head = self.f.log.head_seq
        cf = tm.counterfactual(self.f, self.action, tenant_id=DEFAULT_TENANT)
        self.assertEqual(cf["label"], tm.HYPOTHETICAL)
        self.assertEqual(cf["would_withhold"], [self.m])
        self.assertEqual(self.f.log.head_seq, head)

    def test_erased_input_is_non_replayable_and_never_restored(self) -> None:
        self.f.erase_content(self.m, reason="subject request", actor="dpo")
        r = tm.reconstruct(self.f, self.receipt, tenant_id=DEFAULT_TENANT)
        self.assertEqual(r["replay"]["status"], tm.NON_REPLAYABLE)
        self.assertIn({"memory_id": self.m, "version": 1, "reason": "ERASED"},
                      r["replay"]["missing"])
        x = tm.export(self.f, self.receipt, tenant_id=DEFAULT_TENANT, viewer="ops",
                      include_content=True)
        self.assertNotIn(TEXT, json.dumps(x))
        e = next(i for i in x["exposed"] if i["memory_id"] == self.m)
        self.assertIsNone(e["content"])

    def test_a_missing_artifact_is_non_replayable(self) -> None:
        self.f._emit(Event(type="ContextBuilt", ts=self.f.now(), agent_id="ops", payload={
            "receipt_id": "ctx_ghost", "tenant_id": DEFAULT_TENANT, "agent_id": "ops",
            "selected": [{"kind": "memory", "id": "mem_absent", "version": 1}],
            "excluded": [], "policy_id": "p"}))
        r = tm.reconstruct(self.f, "ctx_ghost", tenant_id=DEFAULT_TENANT)
        self.assertEqual(r["replay"]["status"], tm.NON_REPLAYABLE)
        self.assertEqual(r["replay"]["missing"][0]["reason"], "MISSING_AT_DECISION")


class Clocks(unittest.TestCase):
    def test_late_events_and_skew_are_reported_not_reordered(self) -> None:
        now = [1_000_000]
        f = MemoryFabric(":memory:", auto_activate=True, clock=lambda: now[0])
        self.addCleanup(f.close)
        f.remember("ana", TEXT, scope="team")
        receipt = build_context(f, "ops", "valve 7").receipt["receipt_id"]
        now[0] = 900_000  # a writer whose clock is behind records afterwards
        late = f.remember("bob", "Valve 7 was serviced.", scope="team")
        r = tm.reconstruct(f, receipt, tenant_id=DEFAULT_TENANT)
        self.assertTrue(any(e["earlier_by_ms"] == 100_000 for e in r["clocks"]["late_events"]))
        self.assertNotIn(late, {a["memory_id"] for a in r["available"]})
        self.assertGreaterEqual(r["clocks"]["timestamp_regressions_in_log"], 1)

    def test_valid_time_is_reported_separately(self) -> None:
        f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(f.close)
        m = f.remember("ana", TEXT, scope="team", valid_to=1)
        r = tm.reconstruct(f, build_context(f, "ops", "valve 7", mode="auto").receipt["receipt_id"],
                           tenant_id=DEFAULT_TENANT)
        rows = [e for e in r["exposed"] if e["memory_id"] == m]
        for row in rows:
            self.assertEqual(row["valid_to"], 1)
            self.assertFalse(row["valid_at_decision"])


class Timeline(Base):
    def test_the_timeline_interleaves_decisions_and_changes_in_log_order(self) -> None:
        self.f.revise(self.m, "Valve 7 is safe below 2 bar.", agent_id="ana", reason="new rating")
        t = tm.timeline(self.f, DEFAULT_TENANT, memory_id=self.m)
        kinds = [x["kind"] for x in t]
        self.assertEqual(kinds[0], "change")
        self.assertIn("context", kinds)
        self.assertIn("action", kinds)
        self.assertEqual(kinds[-1], "change")
        self.assertEqual([x["seq"] for x in t], sorted(x["seq"] for x in t))
        self.assertEqual(tm.timeline(self.f, "acme"), [])


class AcrossReopen(unittest.TestCase):
    def test_a_reopened_store_reconstructs_the_same_digest(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.db"
            f = MemoryFabric(path, auto_activate=True)
            f.remember("ana", TEXT, scope="team")
            receipt = build_context(f, "ops", "valve 7").receipt["receipt_id"]
            first = tm.reconstruct(f, receipt, tenant_id=DEFAULT_TENANT)["replay"]
            f.close()
            g = MemoryFabric(path, auto_activate=True)
            try:
                again = tm.reconstruct(g, receipt, tenant_id=DEFAULT_TENANT)["replay"]
            finally:
                g.close()
            self.assertEqual(first["input_digest"], again["input_digest"])
            self.assertEqual(first["log_chain_digest"], again["log_chain_digest"])


class CommandLine(unittest.TestCase):
    def test_list_show_compare_and_export(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "s.db")
            f = MemoryFabric(path, auto_activate=True)
            f.remember("ana", TEXT, scope="team")
            receipt = build_context(f, "ops", "valve 7").receipt["receipt_id"]
            f.close()

            def run(*argv: str) -> tuple[int, str]:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = main(["--db", path, "timemachine", *argv])
                return code, buf.getvalue()

            code, out = run("list", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)[0]["ref"], receipt)
            code, out = run("show", receipt, "--json")
            self.assertEqual(json.loads(out)["replay"]["status"], tm.REPLAYABLE)
            code, out = run("compare", receipt, "--json")
            self.assertEqual(code, 0)
            code, out = run("counterfactual", receipt, "--json")
            self.assertEqual(json.loads(out)["label"], tm.HYPOTHETICAL)
            code, out = run("export", receipt, "--viewer", "ops")
            self.assertNotIn(TEXT, out)
            code, _ = run("show", receipt, "--tenant", "acme")
            self.assertEqual(code, 4)


if __name__ == "__main__":
    unittest.main()
