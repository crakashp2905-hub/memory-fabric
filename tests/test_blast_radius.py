"""Blast radius: exact on reference graphs, honest about what it cannot see.

Traversal is checked against a brute-force reference (repeated relaxation to a
fixed point) on diamonds, cycles, shared sources and random graphs. Impact is
checked end to end on one store: a bad premise with a derived plan, an
independently supported conclusion, an exposure, a citation, a gated action,
a copy sent to another store, and an event that lands after the preview.
"""

from __future__ import annotations

import random
import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
from memorygovfabric.blast_radius import (HARD_MAX_NODES, INFERRED, OBSERVED, PROVEN, BlastGraph,
                                        Edge, NodeRef, TraversalRefused, build, check_fresh,
                                        compare, impact)
from memorygovfabric.correction import StalePreview
from memorygovfabric.governance.firewall import (Firewall, rule_capabilities_must_be_granted,
                                               rule_must_be_active, rule_restricted_stays_private)
from memorygovfabric.justification import JustificationKind, justification_context
from memorygovfabric.model import LifecycleState, Scope


def m(i: str, tenant: str = "t", store: str = "s") -> NodeRef:
    return NodeRef(store, tenant, "memory", i)


def graph(edges: list[tuple[str, str]], confidence: str = PROVEN) -> BlastGraph:
    g = BlastGraph()
    for a, b in edges:
        g.add(Edge(m(a), m(b), "derivation", confidence))
    return g


def reference_reach(edges: list[tuple[str, str]], root: str, reverse: bool = False) -> set[str]:
    reached = {root}
    changed = True
    while changed:
        changed = False
        for a, b in edges:
            src, dst = (b, a) if reverse else (a, b)
            if src in reached and dst not in reached:
                reached.add(dst)
                changed = True
    return reached


def keys(walk_nodes: list[tuple[str, int]]) -> set[str]:
    return {k.rsplit(":", 1)[1] for k, _ in walk_nodes}


class Traversal(unittest.TestCase):
    def test_diamond_visits_the_shared_child_once(self) -> None:
        edges = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]
        walk = graph(edges).traverse(m("a"))
        self.assertEqual(keys(walk.nodes), {"a", "b", "c", "d"})
        self.assertEqual(len(walk.nodes), 4)
        self.assertEqual(dict(walk.nodes)[m("d").key()], 2)
        self.assertEqual(walk.truncated, "")
        self.assertEqual(walk.cycle_edges, [])

    def test_a_cycle_terminates_and_is_reported(self) -> None:
        edges = [("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")]
        walk = graph(edges).traverse(m("a"))
        self.assertEqual(keys(walk.nodes), {"a", "b", "c", "d"})
        self.assertEqual([(e.src.id, e.dst.id) for e in walk.cycle_edges], [("c", "a")])

    def test_shared_source_reverse_finds_every_origin(self) -> None:
        edges = [("s1", "x"), ("s2", "x"), ("s1", "y"), ("x", "z")]
        walk = graph(edges).traverse(m("z"), direction="reverse")
        self.assertEqual(keys(walk.nodes), {"z", "x", "s1", "s2"})

    def test_matches_the_reference_on_random_graphs(self) -> None:
        for seed in range(60):
            rng = random.Random(seed)
            n = rng.randint(2, 25)
            edges = sorted({(str(rng.randrange(n)), str(rng.randrange(n)))
                            for _ in range(rng.randint(1, 3 * n))})
            g = graph(edges)
            for reverse in (False, True):
                root = str(rng.randrange(n))
                with self.subTest(seed=seed, reverse=reverse):
                    walk = g.traverse(m(root), direction="reverse" if reverse else "forward",
                                      max_nodes=HARD_MAX_NODES, max_depth=10_000)
                    self.assertEqual(keys(walk.nodes), reference_reach(edges, root, reverse))
                    self.assertEqual(walk.truncated, "")

    def test_budgets_truncate_visibly(self) -> None:
        chain = [(str(i), str(i + 1)) for i in range(50)]
        g = graph(chain)
        by_depth = g.traverse(m("0"), max_depth=3)
        self.assertEqual(len(by_depth.nodes), 4)
        self.assertEqual(by_depth.truncated, "max_depth")
        by_nodes = g.traverse(m("0"), max_nodes=10)
        self.assertEqual(len(by_nodes.nodes), 10)
        self.assertEqual(by_nodes.truncated, "max_nodes")
        calls = iter(range(1000))
        cancelled = g.traverse(m("0"), cancel=lambda: next(calls) >= 5)
        self.assertEqual(cancelled.truncated, "cancelled")
        self.assertLess(len(cancelled.nodes), 51)

    def test_unbounded_traversal_is_refused(self) -> None:
        g = graph([("a", "b")])
        for bad in (0, -1, HARD_MAX_NODES + 1):
            with self.assertRaises(TraversalRefused):
                g.traverse(m("a"), max_nodes=bad)

    def test_pages_cover_every_node_once(self) -> None:
        g = graph([("r", str(i)) for i in range(23)])
        walk = g.traverse(m("r"))
        seen, cursor = [], 0
        while cursor is not None:
            page = walk.page(cursor, 5)
            seen += [n["node"] for n in page["nodes"]]
            cursor = page["next_cursor"]
        self.assertEqual(seen, [k for k, _ in walk.nodes])

    def test_filters_follow_only_the_asked_evidence(self) -> None:
        g = BlastGraph()
        g.add(Edge(m("a"), m("b"), "derivation", PROVEN))
        g.add(Edge(m("a"), m("c"), "copy", INFERRED))
        g.add(Edge(m("a"), NodeRef("s", "t", "agent", "ann"), "exposure", OBSERVED))
        proven = g.traverse(m("a"), confidence=[PROVEN])
        self.assertEqual(keys(proven.nodes), {"a", "b"})
        exposure = g.traverse(m("a"), kinds=["exposure"])
        self.assertEqual(keys(exposure.nodes), {"a", "ann"})


class Identity(unittest.TestCase):
    def test_cross_tenant_edges_are_refused_and_counted(self) -> None:
        g = BlastGraph()
        self.assertFalse(g.add(Edge(m("a", "t1"), m("b", "t2"), "derivation", PROVEN)))
        self.assertEqual(g.edges, [])
        self.assertEqual(g.refused[0]["reason"], "crosses a tenant boundary")
        self.assertEqual(keys(g.traverse(m("a", "t1")).nodes), {"a"})

    def test_the_same_id_in_two_stores_is_two_nodes(self) -> None:
        one = BlastGraph()
        one.add(Edge(m("x", store="pg"), m("y", store="pg"), "derivation", PROVEN))
        two = BlastGraph()
        two.add(Edge(m("x", store="jsonl"), m("z", store="jsonl"), "derivation", PROVEN))
        merged = one.union(two)
        self.assertEqual(len(merged.nodes()), 4)
        self.assertEqual(keys(merged.traverse(m("x", store="pg")).nodes), {"x", "y"})
        self.assertEqual(keys(merged.traverse(m("x", store="jsonl")).nodes), {"x", "z"})

    def test_unknown_edge_kinds_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            BlastGraph().add(Edge(m("a"), m("b"), "vibes", PROVEN))
        with self.assertRaises(ValueError):
            BlastGraph().add(Edge(m("a"), m("b"), "derivation", "certain"))


class Impact(unittest.TestCase):
    def setUp(self) -> None:
        from memorygovfabric.federation import offer

        permissive = Firewall(rules=(rule_restricted_stays_private, rule_must_be_active,
                                     rule_capabilities_must_be_granted))
        self.fabric = MemoryFabric(":memory:", firewall=permissive, auto_activate=True)
        self.other = MemoryFabric(":memory:", firewall=permissive)
        self.addCleanup(self.fabric.close)
        self.addCleanup(self.other.close)
        f = self.fabric
        self.bad = f.remember("mallory", "valve V2 relief is set to 9 bar", scope="team")
        self.good = f.remember("ana", "valve V2 relief was measured at 4 bar", scope="team")
        self.plan = f.derive("cho", "V2 maintenance plan assumes 9 bar", parents=[self.bad],
                             scope="team")
        self.step = f.derive("cho", "V2 step two follows the plan", parents=[self.plan],
                             scope="team")
        self.both = f.derive(
            "dee", "V2 is inside its envelope", parents=[self.bad, self.good], scope="team",
            context=justification_context([(self.bad, JustificationKind.ALTERNATIVE),
                                           (self.good, JustificationKind.ALTERNATIVE)]))
        self.unrelated = f.remember("ana", "pump P4 bearings replaced", scope="team")
        f.retrieve("ben", "valve V2 relief")
        f.cite("cho", "ep-1", self.bad)
        f.share(self.bad, Scope.FEDERATED, actor="op")
        offer(f, self.bad, self.other, recipient_agent="dan")
        gate = ActionGate(f, ActionPolicy(tools={"vent": ToolRule("vent")},
                                          grants={"cho": frozenset({"vent"})}))
        gate.authorize("vent", "cho", f.certify("c", [self.bad], "cho"))

    def test_the_tiers(self) -> None:
        got = impact(self.fabric, self.bad)
        affected = got["affected"]
        self.assertEqual(set(affected["records"]), {self.plan, self.step})
        self.assertEqual(len(affected["decisions"]), 1)
        self.assertEqual(affected["agents_relied"], ["cho"])
        maybe = got["potentially_affected"]
        self.assertIn("ben", maybe["agents_exposed_only"])
        self.assertNotIn("cho", maybe["agents_exposed_only"])
        self.assertEqual([s["store_id"] for s in maybe["stores"]], [self.other.store_id])
        self.assertEqual(got["not_requiring_invalidation"]["independently_supported"],
                         [self.both])
        for record in (self.good, self.unrelated, self.both):
            self.assertNotIn(record, affected["records"])

    def test_unknown_is_never_empty_and_names_the_peer(self) -> None:
        got = impact(self.fabric, self.bad)
        self.assertTrue(got["unknown"])
        self.assertTrue(any(self.other.store_id in u for u in got["unknown"]))

    def test_the_affected_records_are_what_the_correction_does(self) -> None:
        from memorygovfabric.correction import apply

        got = impact(self.fabric, self.bad)
        apply(self.fabric, self.bad, reason="fabricated", actor="sec-lead",
              preview_digest=got["correction_preview_digest"])
        for record in got["affected"]["records"]:
            self.assertIsNot(self.fabric.state.memories[record].lifecycle_state,
                             LifecycleState.ACTIVE)
        for record in got["not_requiring_invalidation"]["independently_supported"]:
            self.assertIs(self.fabric.state.memories[record].lifecycle_state,
                          LifecycleState.ACTIVE)

    def test_a_late_event_makes_the_preview_stale(self) -> None:
        shown = impact(self.fabric, self.bad)
        self.assertEqual(check_fresh(self.fabric, self.bad, shown["digest"][:16])["digest"],
                         shown["digest"])
        self.fabric.derive("eve", "V2 checklist cites 9 bar", parents=[self.bad], scope="team")
        with self.assertRaises(StalePreview):
            check_fresh(self.fabric, self.bad, shown["digest"])
        diff = compare(shown, impact(self.fabric, self.bad))
        self.assertFalse(diff["same"])
        self.assertEqual(len(diff["changes"]["affected.records"]["added"]), 1)

    def test_a_deleted_descendant_is_not_counted_as_affected(self) -> None:
        self.fabric.quarantine(self.step, reason="superseded", actor="ops")
        got = impact(self.fabric, self.bad)
        self.assertNotIn(self.step, got["affected"]["records"])
        self.assertIn(self.step, got["not_requiring_invalidation"]["already_withdrawn"])

    def test_a_descendant_already_contested_is_listed_not_dropped(self) -> None:
        self.fabric.revise(self.bad, "valve V2 relief is set to 9.5 bar", agent_id="mallory",
                           reason="re-read")
        got = impact(self.fabric, self.bad)
        self.assertIn(self.plan, got["not_requiring_invalidation"]["already_contested"])
        self.assertNotIn(self.plan, got["affected"]["records"])

    def test_the_graph_holds_no_content(self) -> None:
        import json
        dump = json.dumps([e.to_json() for e in build(self.fabric).edges])
        self.assertNotIn("9 bar", dump)
        self.assertNotIn("9 bar", json.dumps(impact(self.fabric, self.bad)))

    def test_impact_is_read_only(self) -> None:
        before = [e.seq for e in self.fabric.log.read()]
        impact(self.fabric, self.bad)
        self.assertEqual([e.seq for e in self.fabric.log.read()], before)


class ProviderCoverage(unittest.TestCase):
    """Copies a gateway delivered to an external provider join the blast radius."""

    def test_provider_copies_unresolved_deliveries_and_unobserved_paths(self) -> None:
        import os
        import tempfile

        from memorygovfabric.gateway import FaultInjectingProvider, LocalSQLiteProvider, MemoryGateway
        from memorygovfabric.identity import ROLE_OPERATOR

        fabric = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(fabric.close)
        fabric.principals.register("bot", b"b" * 32, tenant_id="acme")
        fabric.principals.register("ops", b"o" * 32, tenant_id="acme", roles=[ROLE_OPERATOR])
        bot = fabric.principals.issue("bot", now=fabric.now())
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, "gw.db")
            provider = FaultInjectingProvider(LocalSQLiteProvider())
            gateway = MemoryGateway(fabric, provider, path=path)
            bad = gateway.write(bot, "valve V3 relief is set to 9 bar",
                                idempotency_key="a").memory_id
            gateway.deliver()
            assert bad is not None
            provider.inject("put", *["unavailable"] * 10)  # the provider is down for the update
            gateway.update(bot, bad, "valve V3 relief is set to 9.5 bar", expected_version=1,
                           reason="revised reading")
            plan = fabric.derive("cho", "V3 plan assumes 9 bar", parents=[bad], scope="team")
            gateway.close()
            before = [e.seq for e in fabric.log.read()]
            got = impact(fabric, bad, gateway_db=path)
            without = impact(fabric, bad)
            from memorygovfabric.gateway.contract import parse_contract
            from memorygovfabric.gateway.serving import provider_coverage

            coverage = parse_contract(provider_coverage(path, [bad])["coverage"])
            self.assertEqual([e.seq for e in fabric.log.read()], before)  # read-only
        copies = got["potentially_affected"]["provider_copies"]
        self.assertEqual([(c["memory_id"], c["version"]) for c in copies], [(bad, 1)])
        unknown = " | ".join(got["unknown"])
        self.assertIn(f"provider copy of {bad}", unknown)
        self.assertRegex(unknown, r"put is (pending|dead_letter)")
        self.assertIn("never reconciled", unknown)
        self.assertIn("bypassing the gateway", unknown)
        self.assertIn(plan, got["affected"]["records"])
        # Without the gateway database the result says provider copies were not checked.
        self.assertNotIn("provider_copies", without["potentially_affected"])
        self.assertTrue(any("not checked" in u for u in without["unknown"]))
        self.assertNotIn("9 bar", __import__("json").dumps(got))
        # The same gaps, as a versioned CoverageReport that cannot claim completeness.
        self.assertFalse(coverage.complete)
        self.assertTrue(any("never reconciled" in u for u in coverage.unknowns))
        self.assertTrue(coverage.unobserved)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
