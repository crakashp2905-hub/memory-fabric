"""Memory blast radius: what a memory reached, typed by how each link is known.

One graph over records the store already keeps -- derivation parents, copy
recognition, the exposure log, citations, decision edges, gated and executed
actions, shares to other stores, withdrawals -- so an operator can ask what a
bad memory touched before deciding what to do about it.

Every edge carries **how it is known**, and the three are never merged:

- ``proven``: a recorded dependency. A derivation parent, a decision that
  recorded relying on this exact version, an action that named it as
  evidence, an agent that cited it in an episode.
- ``observed``: something happened that the store saw. The memory was put
  in an agent's context (exposure), sent to another store, withdrawn.
  Exposure is placement in context, not proof the agent used it.
- ``inferred``: a similarity judgement. A recognised copy, a recorded
  relation. Inferred links are shown, never counted as affected.

An impact therefore has three tiers -- **affected** (proven), **potentially
affected** (observed only), and **unknown** (what the store cannot see:
what another store did with its copy, a traversal stopped by its budget) --
plus the records that do *not* need invalidating because independent support
still holds them up. Nothing here claims complete visibility: the unknown
tier is always present and says why.

Read-only. `impact()` binds its result to a digest; `check_fresh()` refuses
with `correction.StalePreview` when anything the impact showed has changed.
"""

from __future__ import annotations

__stability__ = "beta"

import hashlib
import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping

from .correction import StalePreview
from .correction import preview as correction_preview
from .events import EventType
from .incident import _copy_component
from .model import LifecycleState

if TYPE_CHECKING:  # pragma: no cover
    from .fabric import MemoryFabric

NODE_KINDS = ("memory", "agent", "decision", "action", "store")
EDGE_KINDS = ("derivation", "copy", "related", "exposure", "reliance", "dependency", "action",
              "share", "correction")
PROVEN, OBSERVED, INFERRED = "proven", "observed", "inferred"
CONFIDENCE = (PROVEN, OBSERVED, INFERRED)
DEFAULT_MAX_NODES = 5_000
HARD_MAX_NODES = 200_000
"""Traversal refuses a larger budget: an unbounded walk is not a safe default."""
DEFAULT_MAX_DEPTH = 32
WITHDRAWN = {LifecycleState.QUARANTINED, LifecycleState.DEPRECATED, LifecycleState.DELETED}


class TraversalRefused(ValueError):
    """The requested traversal has no safe bound."""


@dataclass(frozen=True, order=True)
class NodeRef:
    """A node's identity: the store and tenant are part of it, so the same id in
    two stores (or two providers) is two nodes."""

    store: str
    tenant: str
    kind: str
    id: str

    def key(self) -> str:
        return f"{self.store}/{self.tenant}/{self.kind}:{self.id}"


@dataclass(frozen=True)
class Edge:
    src: NodeRef
    dst: NodeRef
    kind: str
    confidence: str
    seq: int | None = None
    ts: int | None = None
    version: int | None = None
    detail: str = ""

    def to_json(self) -> dict[str, Any]:
        return {"src": self.src.key(), "dst": self.dst.key(), "kind": self.kind,
                "confidence": self.confidence, "seq": self.seq, "ts": self.ts,
                "version": self.version, "detail": self.detail}


@dataclass
class Traversal:
    root: str
    direction: str
    snapshot_seq: int
    nodes: list[tuple[str, int]] = field(default_factory=list)
    """(node key, depth) in visit order."""
    edges: list[Edge] = field(default_factory=list)
    cycle_edges: list[Edge] = field(default_factory=list)
    """Edges back to a node already on the path to their source."""
    truncated: str = ""
    """Why the walk stopped early: max_nodes, max_depth or cancelled. Empty when complete."""
    elapsed_ms: float = 0.0

    def page(self, cursor: int = 0, size: int = 100) -> dict[str, Any]:
        if size < 1:
            raise ValueError("size must be at least 1")
        chunk = self.nodes[cursor:cursor + size]
        nxt = cursor + size if cursor + size < len(self.nodes) else None
        return {"nodes": [{"node": k, "depth": d} for k, d in chunk], "next_cursor": nxt,
                "total": len(self.nodes), "truncated": self.truncated,
                "snapshot_seq": self.snapshot_seq}


@dataclass
class BlastGraph:
    snapshot_seq: int = 0
    edges: list[Edge] = field(default_factory=list)
    refused: list[dict[str, Any]] = field(default_factory=list)
    """Edges not added because they would cross a tenant boundary."""
    _out: dict[NodeRef, list[Edge]] = field(default_factory=dict, repr=False)
    _in: dict[NodeRef, list[Edge]] = field(default_factory=dict, repr=False)

    # --- construction ---------------------------------------------------------

    def add(self, edge: Edge) -> bool:
        if edge.kind not in EDGE_KINDS or edge.confidence not in CONFIDENCE:
            raise ValueError(f"unknown edge kind or confidence: {edge.kind}/{edge.confidence}")
        if edge.src.tenant != edge.dst.tenant:
            self.refused.append({"src": edge.src.key(), "dst": edge.dst.key(), "kind": edge.kind,
                                 "seq": edge.seq, "reason": "crosses a tenant boundary"})
            return False
        self.edges.append(edge)
        self._out.setdefault(edge.src, []).append(edge)
        self._in.setdefault(edge.dst, []).append(edge)
        return True

    def union(self, other: "BlastGraph") -> "BlastGraph":
        """Both graphs' edges. Node identity includes the store, so nothing is conflated."""
        merged = BlastGraph(snapshot_seq=max(self.snapshot_seq, other.snapshot_seq))
        for e in self.edges + other.edges:
            merged.add(e)
        merged.refused = self.refused + other.refused + merged.refused
        return merged

    def nodes(self) -> set[NodeRef]:
        return set(self._out) | set(self._in)

    # --- traversal -------------------------------------------------------------

    def traverse(self, root: NodeRef, *, direction: str = "forward",
                 max_depth: int = DEFAULT_MAX_DEPTH, max_nodes: int = DEFAULT_MAX_NODES,
                 kinds: Iterable[str] | None = None, confidence: Iterable[str] | None = None,
                 cancel: Callable[[], bool] | None = None) -> Traversal:
        """Breadth-first from `root`, bounded by depth and node budget.

        `kinds` and `confidence` restrict which edges are followed. A budget
        above HARD_MAX_NODES, or a non-positive one, is refused rather than
        treated as unbounded.
        """
        if direction not in ("forward", "reverse"):
            raise ValueError("direction is forward or reverse")
        if not 0 < max_nodes <= HARD_MAX_NODES:
            raise TraversalRefused(f"max_nodes must be in 1..{HARD_MAX_NODES}")
        if not 0 <= max_depth <= 10_000:
            raise TraversalRefused("max_depth must be in 0..10000")
        want_kinds = set(kinds) if kinds is not None else None
        want_conf = set(confidence) if confidence is not None else None
        adjacency = self._out if direction == "forward" else self._in
        started = time.perf_counter()
        result = Traversal(root.key(), direction, self.snapshot_seq)
        parent: dict[NodeRef, NodeRef | None] = {root: None}
        depth = {root: 0}
        result.nodes.append((root.key(), 0))
        queue: deque[NodeRef] = deque([root])
        while queue:
            if cancel is not None and cancel():
                result.truncated = "cancelled"
                break
            node = queue.popleft()
            for edge in sorted(adjacency.get(node, ()), key=_edge_order):
                if want_kinds is not None and edge.kind not in want_kinds:
                    continue
                if want_conf is not None and edge.confidence not in want_conf:
                    continue
                nxt = edge.dst if direction == "forward" else edge.src
                if nxt in depth:
                    if _on_path(parent, node, nxt):
                        result.cycle_edges.append(edge)
                    else:
                        result.edges.append(edge)
                    continue
                if depth[node] + 1 > max_depth:
                    result.truncated = result.truncated or "max_depth"
                    continue
                if len(depth) >= max_nodes:
                    result.truncated = "max_nodes"
                    queue.clear()
                    break
                depth[nxt] = depth[node] + 1
                parent[nxt] = node
                result.nodes.append((nxt.key(), depth[nxt]))
                result.edges.append(edge)
                queue.append(nxt)
        result.elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
        return result


def _edge_order(edge: Edge) -> tuple[str, str, int]:
    return (edge.kind, edge.dst.key() + edge.src.key(), edge.seq or 0)


def _on_path(parent: dict[NodeRef, NodeRef | None], node: NodeRef, target: NodeRef) -> bool:
    cur: NodeRef | None = node
    while cur is not None:
        if cur == target:
            return True
        cur = parent.get(cur)
    return False


# --- building from a store ----------------------------------------------------------

def build(fabric: "MemoryFabric") -> BlastGraph:
    """The graph of one store at its current log position. Read-only."""
    from .actions import reconciliation_ledger

    state = fabric.state
    store = str(fabric.store_id)
    graph = BlastGraph()
    tenant_of = {mid: m.tenant_id for mid, m in state.memories.items()}

    def mem(mid: str, tenant: str | None = None) -> NodeRef:
        return NodeRef(store, tenant or tenant_of.get(mid, "?"), "memory", mid)

    for child, parents in state.parents.items():
        for p in parents:
            graph.add(Edge(mem(p), mem(child), "derivation", PROVEN,
                           version=state.parent_versions.get((child, p))))
    for copy, original in state.copy_of.items():
        for a, b in ((original, copy), (copy, original)):  # one document: symmetric
            graph.add(Edge(mem(a), mem(b), "copy", INFERRED, detail="recognised copy"))
    for (obj, kind), subjects in state.related_to.items():
        for subject in subjects:
            graph.add(Edge(mem(obj), mem(subject), "related", INFERRED, detail=str(kind)))

    actions = {row["key"]: row for row in reconciliation_ledger(fabric)}
    types = [EventType.EXPOSURE_DECIDED, EventType.MEMORY_CITED, EventType.ACTION_GATED,
             EventType.ACTION_EXECUTED, EventType.MEMORY_SHARED, EventType.RETRACTION_REQUESTED,
             EventType.LIFECYCLE_CHANGED, EventType.DECISION_EDGE_RECORDED]
    last_seq = 0
    for event in fabric.log.read_types(types):
        p = event.payload
        seq, ts = event.seq, event.ts
        last_seq = max(last_seq, seq or 0)
        agent = event.agent_id or "unknown"
        mid = str(p.get("memory_id") or "")
        if event.type == EventType.EXPOSURE_DECIDED and p.get("exposed") and mid in tenant_of:
            graph.add(Edge(mem(mid), NodeRef(store, _tenant(p, mid, tenant_of), "agent", agent),
                           "exposure", OBSERVED, seq, ts, p.get("version")))
        elif event.type == EventType.MEMORY_CITED and mid in tenant_of:
            graph.add(Edge(mem(mid), NodeRef(store, _tenant(p, mid, tenant_of), "agent", agent),
                           "reliance", PROVEN, seq, ts, detail=f"cited in {event.episode_id}"))
        elif event.type == EventType.ACTION_GATED:
            for ev_mid, version in p.get("evidence") or ():
                if ev_mid in tenant_of:
                    graph.add(Edge(mem(ev_mid),
                                   NodeRef(store, _tenant(p, ev_mid, tenant_of), "decision",
                                           f"gate:{seq}"),
                                   "dependency", PROVEN, seq, ts, version,
                                   detail=f"{p.get('tool')} {'allowed' if p.get('allowed') else 'refused'}"))
        elif event.type == EventType.ACTION_EXECUTED:
            key = str(p.get("key", ""))
            status = actions.get(key, {}).get("status", "unknown")
            for ev_mid, version in p.get("evidence") or ():
                if ev_mid in tenant_of:
                    graph.add(Edge(mem(ev_mid),
                                   NodeRef(store, _tenant(p, ev_mid, tenant_of), "action", key),
                                   "action", PROVEN, seq, ts, version,
                                   detail=f"{p.get('tool')} {p.get('outcome')} ({status})"))
        elif event.type == EventType.MEMORY_SHARED and mid in tenant_of:
            graph.add(Edge(mem(mid), NodeRef(store, tenant_of[mid], "store",
                                             str(p.get("recipient_store_id"))),
                           "share", OBSERVED, seq, ts, p.get("version"),
                           detail=f"imported as {p.get('imported_memory_id')}"))
        elif event.type == EventType.RETRACTION_REQUESTED:
            origin = str(p.get("origin_memory_id") or "")
            if origin in tenant_of:
                graph.add(Edge(NodeRef(store, tenant_of[origin], "agent", agent), mem(origin),
                               "correction", OBSERVED, seq, ts, detail="retraction requested"))
        elif event.type == EventType.LIFECYCLE_CHANGED and mid in tenant_of \
                and str(p.get("to")) in {s.value for s in WITHDRAWN}:
            graph.add(Edge(NodeRef(store, tenant_of[mid], "agent", agent), mem(mid),
                           "correction", OBSERVED, seq, ts, detail=f"withdrawn: {p.get('to')}"))
        elif event.type == EventType.DECISION_EDGE_RECORDED:
            edge = p.get("edge") or {}
            evidence = edge.get("evidence") or {}
            ev_mid = str(evidence.get("memory_id") or "")
            relation = edge.get("relation")
            decision = str(edge.get("decision_id", ""))
            if relation == "relied_on" and ev_mid in tenant_of:
                graph.add(Edge(mem(ev_mid), NodeRef(store, tenant_of[ev_mid], "decision", decision),
                               "dependency", PROVEN, seq, ts, evidence.get("version"),
                               detail="relied_on"))
    graph.snapshot_seq = max(last_seq, _head(fabric))
    return graph


def _tenant(payload: Mapping[str, Any], mid: str, tenant_of: dict[str, str]) -> str:
    """The event's own tenant when it names one, so a mismatch is refused, not hidden."""
    return str(payload.get("tenant_id") or tenant_of[mid])


def _head(fabric: "MemoryFabric") -> int:
    seq = 0
    for event in fabric.log.read():
        seq = max(seq, event.seq or 0)
    return seq


# --- impact -----------------------------------------------------------------------

def impact(fabric: "MemoryFabric", memory_id: str, *, max_depth: int = DEFAULT_MAX_DEPTH,
           max_nodes: int = DEFAULT_MAX_NODES, gateway_db: str | None = None) -> dict[str, Any]:
    """What withdrawing `memory_id` would touch, in three tiers, with a digest.

    With `gateway_db`, copies the Memory Security Gateway delivered to an external
    provider are joined in: an acknowledged copy is potentially affected (anything
    reading the provider may have seen it), an unresolved delivery or a reconcile
    that flagged the record is unknown, and the provider paths the gateway cannot
    observe are listed as unknown. Without it, the result says provider copies were
    not checked.
    """
    from .correction import status as delivery_status

    state = fabric.state
    if memory_id not in state.memories:
        raise KeyError(memory_id)
    graph = build(fabric)
    root = NodeRef(str(fabric.store_id), state.memories[memory_id].tenant_id, "memory", memory_id)
    walk = graph.traverse(root, max_depth=max_depth, max_nodes=max_nodes)
    pre = correction_preview(fabric, memory_id)

    # Downstream reached by proven links, through records that would actually fall.
    falls = set(pre.would_contest) | set(pre.copies) | {memory_id}
    decisions: dict[str, list[str]] = {}
    actions: dict[str, list[str]] = {}
    relied: dict[str, list[str]] = {}
    exposed: dict[str, list[str]] = {}
    stores: list[dict[str, Any]] = []
    related: set[str] = set()
    for edge in walk.edges:
        if edge.src.kind != "memory" or edge.src.id not in falls:
            if edge.kind == "related" and edge.src.id in falls:
                related.add(edge.dst.id)
            continue
        if edge.kind == "dependency":
            decisions.setdefault(edge.dst.id, []).append(edge.src.id)
        elif edge.kind == "action":
            actions.setdefault(edge.dst.id, []).append(edge.src.id)
        elif edge.kind == "reliance":
            relied.setdefault(edge.dst.id, []).append(edge.src.id)
        elif edge.kind == "exposure":
            exposed.setdefault(edge.dst.id, []).append(edge.src.id)
        elif edge.kind == "related":
            related.add(edge.dst.id)
    deliveries = {d["store_id"]: d["state"] for d in delivery_status(fabric, memory_id)}
    for edge in walk.edges:
        if edge.kind == "share" and edge.src.id in falls:
            stores.append({"store_id": edge.dst.id, "via": edge.src.id,
                           "acknowledgement": deliveries.get(edge.dst.id, "not yet requested")})

    from .actions import reconciliation_ledger
    ledger = {row["key"]: row for row in reconciliation_ledger(fabric)}
    pending = sorted(k for k in actions if ledger.get(k, {}).get("status") == "unknown")
    done = sorted(k for k in actions if k not in pending)
    descendants = _descendants(state, memory_id)
    already_withdrawn = sorted(m for m in descendants
                               if state.memories[m].lifecycle_state in WITHDRAWN)
    # A descendant already contested (by a revision of this memory, say) is held for
    # review, so the correction would not touch it; it is listed, not dropped.
    already_contested = sorted(m for m in descendants
                               if state.memories[m].lifecycle_state is LifecycleState.CONTESTED
                               and m not in falls)

    unknown: list[str] = []
    if walk.truncated:
        unknown.append(f"traversal stopped at {walk.truncated}: nodes beyond it were not visited")
    for s in stores:
        unknown.append(f"store {s['store_id']} holds a copy: what it derived from it, and who "
                       f"it showed it to, is not visible from here "
                       f"(acknowledgement: {s['acknowledgement']})")
    unknown.append("agents outside this store, and uses of retrieved text that were not cited "
                   "or recorded as evidence, are not visible")
    provider: dict[str, Any] | None = None
    if gateway_db is None:
        unknown.append("copies at external memory providers were not checked: no gateway "
                       "database was given")
    else:
        from .gateway.serving import provider_coverage

        provider = provider_coverage(gateway_db, falls)
        for row in provider["unresolved_deliveries"]:
            unknown.append(f"provider copy of {row['memory_id']} in namespace "
                           f"{row['namespace']}: {row['op']} is {row['state']}, so whether "
                           "the provider holds it is not known")
        for namespace, rec in provider["reconcile"].items():
            if not rec["reconciled"]:
                unknown.append(f"namespace {namespace} was never reconciled: out-of-band "
                               "changes at the provider are not known")
            elif not rec["complete"]:
                unknown.append(f"the last reconcile of namespace {namespace} did not finish")
            for kind, ids in rec.get("flagged", {}).items():
                unknown.append(f"the last reconcile of namespace {namespace} found "
                               f"{kind.replace('_', ' ')}: {', '.join(ids)}")
        for path in provider["unobserved_paths"]:
            unknown.append(f"not observed by the gateway: {path}")

    result: dict[str, Any] = {
        "memory_id": memory_id,
        "snapshot_seq": graph.snapshot_seq,
        "affected": {
            "records": sorted(set(pre.would_contest) | set(pre.copies)),
            "decisions": sorted(decisions),
            "actions_executed": done,
            "agents_relied": sorted(relied),
        },
        "potentially_affected": {
            "agents_exposed_only": sorted(set(exposed) - set(relied)),
            "stores": sorted(stores, key=lambda s: str(s["store_id"])),
            "actions_pending_reconciliation": pending,
            "records_related_by_similarity": sorted(related - falls),
            **({"provider_copies": provider["provider_copies"]} if provider else {}),
        },
        "unknown": unknown,
        "not_requiring_invalidation": {
            "independently_supported": sorted(pre.would_survive),
            "already_withdrawn": already_withdrawn,
            "already_contested": already_contested,
        },
        "refused_edges": len(graph.refused),
        "traversal": {"nodes": len(walk.nodes), "truncated": walk.truncated,
                      "elapsed_ms": walk.elapsed_ms, "max_nodes": max_nodes,
                      "max_depth": max_depth},
        "correction_preview_digest": pre.digest,
        "caveat": ("Affected means a recorded dependency; exposure is placement in context, "
                   "not proof of use; similarity is never counted as affected. "
                   "This is what the store can see, not everything that happened."),
    }
    result["digest"] = _digest(result)
    return result


def _descendants(state: Any, memory_id: str) -> set[str]:
    out: set[str] = set()
    frontier = [memory_id, *(_copy_component(state, memory_id))]
    while frontier:
        for child in state.children.get(frontier.pop(), ()):
            if child not in out:
                out.add(child)
                frontier.append(child)
    return out


def _digest(result: dict[str, Any]) -> str:
    basis = {k: result[k] for k in ("memory_id", "affected", "potentially_affected",
                                    "not_requiring_invalidation", "correction_preview_digest")}
    return hashlib.sha256(json.dumps(basis, sort_keys=True, default=str).encode()).hexdigest()


def check_fresh(fabric: "MemoryFabric", memory_id: str, digest: str) -> dict[str, Any]:
    """Recompute the impact and refuse if it is not the one that was shown."""
    current = impact(fabric, memory_id)
    if len(digest) < 12 or not current["digest"].startswith(digest):
        raise StalePreview(f"the impact of {memory_id} changed since it was shown: preview again")
    return current


def _norm(items: Iterable[Any]) -> set[str]:
    return {json.dumps(x, sort_keys=True) for x in items}


def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Read-only difference between two impacts of the same memory."""
    out: dict[str, Any] = {"memory_id": after["memory_id"],
                           "same": before["digest"] == after["digest"], "changes": {}}
    for tier in ("affected", "potentially_affected", "not_requiring_invalidation"):
        for key, value in after[tier].items():
            old = before[tier].get(key, [])
            added, removed = _norm(value) - _norm(old), _norm(old) - _norm(value)
            if added or removed:
                out["changes"][f"{tier}.{key}"] = {
                    "added": [json.loads(x) for x in sorted(added)],
                    "removed": [json.loads(x) for x in sorted(removed)]}
    return out
