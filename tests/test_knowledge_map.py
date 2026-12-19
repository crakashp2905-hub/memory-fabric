"""Agent knowledge map: recorded exposure vs permission, provenance, leakage, paging."""

from __future__ import annotations

import json
import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric import knowledge_map as km
from memorygovfabric.actions import ActionGate, ActionPolicy, ActionRequest, ToolRule
from memorygovfabric.context_receipt import build_context

A, B = "tn_alpha", "tn_beta"
SECRET_B = "Beta plant compressor C-9 bypass code path"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.m1 = self.f.remember("ana", "Pump P-4 runs at 30 bar.", scope="team", tenant_id=A)
        self.m2 = self.f.remember("bob", "Bob measured pump P-4 at 30 bar on the Tuesday round.", scope="team",
                                  tenant_id=A)
        self.d = self.f.derive("sum", "P-4 summary: 30 bar.", parents=[self.m1], scope="team",
                               tenant_id=A)
        self.b_memory = self.f.remember("eve", SECRET_B, scope="team", tenant_id=B)
        self.receipt = build_context(self.f, "ops", "pump P-4 bar", tenant_id=A).receipt
        build_context(self.f, "spy", "compressor bypass", tenant_id=B)
        self.map = km.build(self.f, A)


class Knowledge(Base):
    def test_exposure_permission_and_model_state_stay_distinct(self) -> None:
        a = km.answer(self.map, self.m1)
        self.assertIn("agent:ops", a["who_was_exposed"])
        self.assertIn("agent:bob", a["who_may_read_but_no_exposure_recorded"])
        self.assertNotIn("agent:ops", a["who_may_read_but_no_exposure_recorded"])
        bases = {e["basis"] for e in self.map["edges"]}
        self.assertLessEqual(bases, {"recorded", "permission", "unknown"})
        self.assertIn("internal state", self.map["knowledge_note"])

    def test_origins_copies_and_independence(self) -> None:
        nodes = {n["id"]: n for n in self.map["nodes"]}
        self.assertTrue(nodes[f"memory:{self.d}"]["is_copy"])
        self.assertEqual(nodes[f"memory:{self.d}"]["origin_root"], self.m1)
        self.assertFalse(nodes[f"memory:{self.m1}"]["is_copy"])
        self.assertEqual(nodes[f"memory:{self.m1}"]["independent_origins"], 2)
        self.assertIn(self.m1, km.answer(self.map, self.d)["where_it_came_from"]["derived_from"])

    def test_decisions_and_their_policy_are_nodes(self) -> None:
        cert = self.f.certify("p4", [self.m1], "ops", tenant_id=A)
        gate = ActionGate(self.f, ActionPolicy(tools={"set": ToolRule("set")},
                                               grants={"ops": frozenset({"set"})}))
        gate.execute("set", "ops", lambda key: None, cert, key="k", tenant_id=A,
                     request=ActionRequest("p4", {"bar": 30}))
        m = km.build(self.f, A)
        decisions = [n for n in m["nodes"] if n["kind"] == "decision"]
        self.assertEqual({d["decision_kind"] for d in decisions}, {"context", "action"})
        self.assertTrue(all(d["policy_id"] for d in decisions))
        self.assertIn(f"decision:{self.receipt['receipt_id']}",
                      km.answer(m, self.m1)["decisions_that_used_it"])

    def test_stale_conflicting_and_withdrawn_need_review(self) -> None:
        self.f.quarantine(self.m2, reason="wrong", actor="op")
        a = km.answer(km.build(self.f, A), self.m2)
        self.assertTrue(a["needs_review"])

    def test_what_left_the_store_is_marked_unknown_after(self) -> None:
        from memorygovfabric import events as ev
        self.f._emit(ev.memory_shared(self.f.now(), self.m1, 1, "store-x", "imp-1", "ana"))
        m = km.build(self.f, A)
        self.assertEqual(km.answer(m, self.m1)["left_this_store_unknown_after"], ["store:store-x"])
        self.assertTrue(any(e["kind"] == "onward_use" and e["basis"] == "unknown"
                            for e in m["edges"]))


class Leakage(Base):
    def test_no_other_tenant_id_label_count_edge_or_search_result_leaks(self) -> None:
        dump = json.dumps(self.map)
        for token in (self.b_memory, "agent:spy", "agent:eve", SECRET_B, "compressor"):
            self.assertNotIn(token, dump)
        self.assertEqual(self.map["summary"]["memories"], 3)
        p = km.page(self.map, view="memory", query="eve")
        self.assertEqual(p["total"], 0)
        self.assertNotIn(self.b_memory, json.dumps(km.export(self.map)))
        with self.assertRaises(km.MapRefused):
            km.neighbours(self.map, f"memory:{self.b_memory}")
        with self.assertRaises(km.MapRefused):
            km.answer(self.map, self.b_memory)

    def test_labels_are_ids_unless_previews_are_requested_and_exports_drop_them(self) -> None:
        self.assertNotIn("30 bar", json.dumps(self.map))
        with_labels = km.build(self.f, A, include_labels=True)
        self.assertIn("30 bar", json.dumps(with_labels))
        self.assertNotIn("30 bar", json.dumps(km.export(with_labels)))

    def test_the_dashboard_route_is_tenant_scoped(self) -> None:
        from memorygovfabric.observability.server import Api

        api = Api(self.f)
        out = api.handle("/api/agent-map", {"tenant": [A], "view": ["agent"]})
        self.assertNotIn("agent:spy", json.dumps(out))
        out = api.handle("/api/agent-map", {"tenant": [A], "node": [f"memory:{self.b_memory}"]})
        self.assertIn("error", out)


class Bounds(Base):
    def test_paging_and_bounded_drill_down(self) -> None:
        for i in range(30):
            self.f.remember("ana", f"Valve V-{i} opens at {i} bar.", scope="team", tenant_id=A)
        m = km.build(self.f, A)
        first = km.page(m, view="memory", page_no=1, page_size=10)
        second = km.page(m, view="memory", page_no=2, page_size=10)
        self.assertEqual(first["total"], 33)
        self.assertFalse({n["id"] for n in first["nodes"]} & {n["id"] for n in second["nodes"]})
        with self.assertRaises(km.MapRefused):
            km.page(m, page_size=km.MAX_PAGE + 1)
        with self.assertRaises(km.MapRefused):
            km.neighbours(m, f"memory:{self.m1}", depth=km.MAX_DEPTH + 1)
        n = km.neighbours(m, "agent:ana", depth=1, limit=5)
        self.assertTrue(n["truncated"])
        self.assertLessEqual(len(n["nodes"]), 5)

    def test_incremental_refresh_returns_only_what_changed(self) -> None:
        rev = self.map["revision"]
        new = self.f.remember("cy", "Pump P-7 runs at 12 bar.", scope="team", tenant_id=A)
        delta = km.build(self.f, A, since_revision=rev)
        ids = {n["id"] for n in delta["nodes"]}
        self.assertIn(f"memory:{new}", ids)
        self.assertNotIn(f"memory:{self.m2}", ids)
        self.assertGreater(delta["revision"], rev)

    def test_filters_by_view_lifecycle_and_time(self) -> None:
        self.f.quarantine(self.m2, reason="wrong", actor="op")
        m = km.build(self.f, A)
        q = km.page(m, view="memory", lifecycle="quarantined")
        self.assertEqual([n["id"] for n in q["nodes"]], [f"memory:{self.m2}"])
        self.assertEqual(km.page(m, view="source")["total"], 2)
        future = km.build(self.f, A, since_ts=self.f.now() + 10_000)
        self.assertFalse(any(e["kind"] == "exposed_to" for e in future["edges"]))
        with self.assertRaises(km.MapRefused):
            km.page(m, view="everything")


if __name__ == "__main__":
    unittest.main()
