"""NMO Phase III P1 (checklist 5.2): typed mechanistic graph -- nodes, edges, bounded
traversal, consistency, compaction, stale-edge invalidation, tenant-scoped export."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.schema import RelationshipStrength
from memory_fabric_neural.provenance.graph import (
    Edge,
    GraphConsistencyError,
    MechanisticGraph,
    Node,
)
from memory_fabric_neural.runtime.permissions import CrossTenantAccessError, TenantCredential


class NodesAndEdges(unittest.TestCase):
    def test_an_unknown_node_kind_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Node(kind="not-a-real-kind", node_id="x", tenant="t")

    def test_an_edge_referencing_a_missing_node_is_rejected(self) -> None:
        g = MechanisticGraph()
        g.add_node(Node("memory", "m1", "t"))
        with self.assertRaises(GraphConsistencyError):
            g.add_edge(Edge("m1", "nonexistent", RelationshipStrength.OBSERVED))

    def test_an_edge_crossing_tenants_is_rejected(self) -> None:
        g = MechanisticGraph()
        g.add_node(Node("memory", "m1", "tenant-a"))
        g.add_node(Node("neuron", "n1", "tenant-b"))
        with self.assertRaises(GraphConsistencyError):
            g.add_edge(Edge("m1", "n1", RelationshipStrength.OBSERVED))


class Traversal(unittest.TestCase):
    def setUp(self) -> None:
        self.g = MechanisticGraph()
        for nid, kind in [("src", "source"), ("m1", "memory"), ("n1", "neuron"), ("d1", "decision")]:
            self.g.add_node(Node(kind, nid, "t"))
        self.g.add_edge(Edge("src", "m1", RelationshipStrength.OBSERVED))
        self.g.add_edge(Edge("m1", "n1", RelationshipStrength.OBSERVED))
        self.g.add_edge(Edge("n1", "d1", RelationshipStrength.EXPERIMENTALLY_SUPPORTED))

    def test_traverse_follows_multiple_hops(self) -> None:
        reached = self.g.traverse("src", direction="out")
        self.assertEqual(reached, {"src", "m1", "n1", "d1"})

    def test_bounded_traversal_stops_at_max_depth(self) -> None:
        reached = self.g.traverse("src", direction="out", max_depth=1)
        self.assertEqual(reached, {"src", "m1"})

    def test_decision_dependencies_traverses_backward(self) -> None:
        deps = self.g.decision_dependencies("d1")
        self.assertEqual(deps, {"d1", "n1", "m1", "src"})

    def test_memory_ancestry_and_reverse_lineage_both_traverse_inward(self) -> None:
        self.assertEqual(self.g.memory_ancestry("m1"), {"m1", "src"})
        self.assertEqual(self.g.reverse_neural_lineage("n1"), {"n1", "m1", "src"})


class StaleEdgesAndCompaction(unittest.TestCase):
    def test_invalidate_stale_edges_removes_expired_ones(self) -> None:
        g = MechanisticGraph()
        g.add_node(Node("memory", "m1", "t"))
        g.add_node(Node("neuron", "n1", "t"))
        g.add_edge(Edge("m1", "n1", RelationshipStrength.OBSERVED,
                        validity_interval=("rev-01", "rev-05")))
        removed = g.invalidate_stale_edges(current_revision="rev-10")
        self.assertEqual(len(removed), 1)
        self.assertEqual(g.neighbors("m1"), [])

    def test_an_edge_with_no_end_validity_is_never_invalidated(self) -> None:
        g = MechanisticGraph()
        g.add_node(Node("memory", "m1", "t"))
        g.add_node(Node("neuron", "n1", "t"))
        g.add_edge(Edge("m1", "n1", RelationshipStrength.OBSERVED))
        removed = g.invalidate_stale_edges(current_revision="rev-999")
        self.assertEqual(removed, [])

    def test_compact_removes_only_fully_disconnected_nodes(self) -> None:
        g = MechanisticGraph()
        g.add_node(Node("memory", "m1", "t"))
        g.add_node(Node("neuron", "n1", "t"))
        g.add_node(Node("memory", "orphan", "t"))
        g.add_edge(Edge("m1", "n1", RelationshipStrength.OBSERVED))
        removed_count = g.compact()
        self.assertEqual(removed_count, 1)
        self.assertNotIn("orphan", g._nodes)
        self.assertIn("m1", g._nodes)


class TenantScopedExport(unittest.TestCase):
    def test_export_only_includes_the_credentials_own_tenant(self) -> None:
        g = MechanisticGraph()
        g.add_node(Node("memory", "a-mem", "tenant-a"))
        g.add_node(Node("memory", "b-mem", "tenant-b"))
        cred = TenantCredential("tenant-a", "agent-1", frozenset())
        exported = g.export(cred)
        ids = {n["node_id"] for n in exported["nodes"]}
        self.assertEqual(ids, {"a-mem"})

    def test_require_tenant_access_rejects_a_foreign_tenant(self) -> None:
        g = MechanisticGraph()
        g.add_node(Node("memory", "m1", "tenant-a"))
        cred = TenantCredential("tenant-b", "agent-1", frozenset())
        with self.assertRaises(CrossTenantAccessError):
            g.require_tenant_access("m1", cred)


if __name__ == "__main__":
    unittest.main()
