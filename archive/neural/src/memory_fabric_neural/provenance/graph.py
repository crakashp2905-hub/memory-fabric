"""Mechanistic graph (checklist 5.2, P1): a typed graph over already-computed artifacts --
memories, tokens, neurons, features, circuits, models, interventions, decisions, outcomes.
Every edge's strength is a `RelationshipStrength` (the same vocabulary `semantic_roles.py` and
`binding.py` already use), and no edge carries authority: this is a read/query structure over
evidence this package already produced, never a path into governance (checklist: 'integrate
with existing influence graph without transferring authority via neural edges')."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..capture.schema import RelationshipStrength
from ..runtime.permissions import CrossTenantAccessError, TenantCredential

NODE_KINDS = ("source", "memory", "token", "neuron", "feature", "circuit", "model",
              "intervention", "decision", "outcome")


@dataclass(frozen=True)
class Node:
    kind: str
    node_id: str
    tenant: str

    def __post_init__(self) -> None:
        if self.kind not in NODE_KINDS:
            raise ValueError(f"unknown node kind {self.kind!r}; known: {NODE_KINDS}")


@dataclass(frozen=True)
class Edge:
    source: str  # node_id
    target: str  # node_id
    strength: RelationshipStrength
    receipt_id: str | None = None
    model_version: str | None = None
    experiment_id: str | None = None
    scope: str = "private"
    uncertainty: tuple[float, float] | None = None
    validity_interval: tuple[str, str | None] = ("", None)  # (valid_from, valid_until or None)


class GraphConsistencyError(ValueError):
    pass


class MechanisticGraph:
    """checklist 5.2: bounded traversal, consistency, compaction, stale-edge invalidation,
    tenant access, safe export. One graph per tenant scope in practice (nodes carry their own
    tenant; cross-tenant edges are rejected at add time, not filtered after the fact)."""

    def __init__(self) -> None:
        self._nodes: dict[str, Node] = {}
        self._edges: list[Edge] = []

    def add_node(self, node: Node) -> None:
        self._nodes[node.node_id] = node

    def add_edge(self, edge: Edge) -> None:
        if edge.source not in self._nodes or edge.target not in self._nodes:
            raise GraphConsistencyError(
                f"edge {edge.source!r} -> {edge.target!r} references a node not in the graph"
            )
        if self._nodes[edge.source].tenant != self._nodes[edge.target].tenant:
            raise GraphConsistencyError(
                f"edge {edge.source!r} -> {edge.target!r} crosses a tenant boundary "
                f"({self._nodes[edge.source].tenant!r} -> {self._nodes[edge.target].tenant!r})"
            )
        self._edges.append(edge)

    def neighbors(self, node_id: str, *, direction: str = "out") -> list[Edge]:
        if direction == "out":
            return [e for e in self._edges if e.source == node_id]
        if direction == "in":
            return [e for e in self._edges if e.target == node_id]
        raise ValueError(f"direction must be 'in' or 'out', got {direction!r}")

    def traverse(self, start: str, *, direction: str = "out", max_depth: int = 10) -> set[str]:
        """checklist 5.2: 'bounded traversal.' Breadth-first, never visits more than
        `max_depth` hops from `start`, and never loops forever on a cycle (visited set)."""
        visited = {start}
        frontier = {start}
        for _ in range(max_depth):
            next_frontier = set()
            for node_id in frontier:
                for edge in self.neighbors(node_id, direction=direction):
                    other = edge.target if direction == "out" else edge.source
                    if other not in visited:
                        visited.add(other)
                        next_frontier.add(other)
            if not next_frontier:
                break
            frontier = next_frontier
        return visited

    def memory_ancestry(self, memory_id: str) -> set[str]:
        """checklist 5.2: 'memory ancestry.' Every node reachable upstream (incoming edges)."""
        return self.traverse(memory_id, direction="in")

    def reverse_neural_lineage(self, component_id: str) -> set[str]:
        """checklist 5.2: 'reverse neural lineage.' Same traversal, named for the component
        (neuron/feature/circuit) direction this item asks about -- identical mechanism,
        different starting node kind."""
        return self.traverse(component_id, direction="in")

    def decision_dependencies(self, decision_id: str) -> set[str]:
        """checklist 5.2: 'decision dependencies.'"""
        return self.traverse(decision_id, direction="in")

    def invalidate_stale_edges(self, *, current_revision: str) -> list[Edge]:
        """checklist 5.2: 'stale-edge invalidation.' Returns (and removes) every edge whose
        validity_interval's end has passed `current_revision`, compared lexicographically --
        callers must use revision strings that sort correctly that way (e.g. zero-padded, or
        this repo's own monotonically-increasing revision IDs), the same assumption
        lexicographic version comparisons make anywhere in this codebase."""
        stale = [e for e in self._edges
                 if e.validity_interval[1] is not None and e.validity_interval[1] <= current_revision]
        self._edges = [e for e in self._edges if e not in stale]
        return stale

    def compact(self) -> int:
        """checklist 5.2: 'compaction.' Removes nodes with no edges at all; returns the count
        removed. Never removes a node that still has an edge, even a stale one not yet
        invalidated."""
        connected = {e.source for e in self._edges} | {e.target for e in self._edges}
        orphans = [nid for nid in self._nodes if nid not in connected]
        for nid in orphans:
            del self._nodes[nid]
        return len(orphans)

    def export(self, credential: TenantCredential) -> dict:
        """checklist 5.2: 'safe graph export.' Only the calling credential's own tenant's
        nodes and edges are exported, regardless of what else the graph holds."""
        nodes = {nid: n for nid, n in self._nodes.items() if n.tenant == credential.tenant}
        edges = [e for e in self._edges if e.source in nodes and e.target in nodes]
        return {
            "nodes": [{"kind": n.kind, "node_id": n.node_id} for n in nodes.values()],
            "edges": [{"source": e.source, "target": e.target, "strength": e.strength.value}
                      for e in edges],
        }

    def require_tenant_access(self, node_id: str, credential: TenantCredential) -> None:
        node = self._nodes.get(node_id)
        if node is not None and node.tenant != credential.tenant:
            raise CrossTenantAccessError(credential, node.tenant)
