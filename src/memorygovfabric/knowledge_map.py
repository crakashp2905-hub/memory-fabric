"""Agent knowledge map: who was exposed to what, where it came from, and what changed.

This extends the dashboard's memory graph (`observability.control.graph`) with the
other things an operator asks about. It is a projection of the event log and the
current state, scoped to **one tenant**, and it never claims to know what a model
holds internally.

**Nodes:**

- agents: authors, exposed agents, acting agents;
- sources: the origin each memory traces back to;
- memories;
- decisions: context bundles and gated actions;
- providers and peer stores a memory left for.

**Edges.** Each edge carries a `basis`, so the three different things an operator
may mean by "knows" stay apart:

| basis | meaning |
|---|---|
| `recorded` | an event says it happened: authored, exposed, used in a decision, derived, copied, shared |
| `permission` | the agent *may* read the memory now under scope rules; nothing says it did |
| `unknown` | the memory left this store (a peer or a provider); what happened next was not recorded here |

There is no `inferred knowledge` edge from recorded exposure to model state:
exposure means the memory was placed in an agent's context, not that the
agent remembers or believes it.

**Per memory:** its origin root, whether it is a copy, how many independent
origins share its claim, lifecycle, staleness (validity ended), open conflicts.

**Leakage control.** Every node, edge, count, search result and export is
computed from this tenant's memories only. Another tenant's ids, labels and
counts never appear, not even as totals. Labels are ids unless the caller asks
for previews, and previews have secret values masked.

**Revision and refresh.** The map carries the log head it was built at
(`revision`). `since` returns only nodes and edges touched by events after a
revision, so a client can refresh incrementally.

**Bounds.** Results are paginated server-side (`page`, `page_size` up to 500).
Drill-down (`neighbours`) is bounded by depth (at most 3) and node count.
"""

from __future__ import annotations

__stability__ = "experimental"

import hashlib
import json
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from .events import EventType
from .model import EXPOSABLE_STATES, visible_to

if TYPE_CHECKING:  # pragma: no cover
    from .fabric import MemoryFabric

SCHEMA = "memory-fabric.knowledge-map/1"
MAX_PAGE = 500
MAX_DEPTH = 3
MAX_NEIGHBOURS = 500
VIEWS = ("agent", "source", "memory", "decision")

_EVENTS = (EventType.MEMORY_CREATED, EventType.EXPOSURE_DECIDED, EventType.CONTEXT_BUILT,
           EventType.ACTION_GATED, EventType.COPY_RECOGNISED, EventType.MEMORY_SHARED,
           EventType.CONFLICT_DETECTED, EventType.LIFECYCLE_CHANGED,
           EventType.MEMORY_VERSIONED)


class MapRefused(ValueError):
    """A request outside the map's bounds or its tenant."""


def _memory_id(payload: "Mapping[str, Any]") -> str | None:
    if payload.get("memory_id"):
        return str(payload["memory_id"])
    memory = payload.get("memory")
    return str(memory["id"]) if isinstance(memory, dict) and memory.get("id") else None


def build(fabric: "MemoryFabric", tenant_id: str, *, since_ts: int | None = None,
          until_ts: int | None = None, include_labels: bool = False,
          since_revision: int | None = None,
          gateway_db: str | None = None) -> dict[str, Any]:
    """The whole map for one tenant (unpaginated; `page` slices it)."""
    if callable(getattr(fabric, "refresh", None)):
        fabric.refresh()
    state = fabric.state
    mine = {mid: m for mid, m in state.memories.items() if m.tenant_id == tenant_id}
    revision = fabric.log.head_seq
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    touched: set[str] = set()

    def node(nid: str, kind: str, **extra: Any) -> None:
        nodes.setdefault(nid, {"id": nid, "kind": kind, **extra})

    def edge(src: str, dst: str, kind: str, basis: str, **extra: Any) -> None:
        key = (src, dst, kind)
        if key in edges:
            edges[key]["count"] += 1
            edges[key]["last_seq"] = max(edges[key]["last_seq"], extra.get("seq") or 0)
        else:
            edges[key] = {"from": src, "to": dst, "kind": kind, "basis": basis, "count": 1,
                          "last_seq": extra.get("seq") or 0}

    def in_window(ts: int) -> bool:
        return (since_ts is None or ts >= since_ts) and (until_ts is None or ts < until_ts)

    conflicts: dict[str, set[str]] = {}
    for e in fabric.log.read_types(_EVENTS):
        p = e.payload
        seq = e.seq or 0
        if not in_window(e.ts):
            continue
        late = since_revision is not None and seq > since_revision
        if e.type == EventType.MEMORY_CREATED:
            mid = _memory_id(p)
            if mid in mine:
                author = mine[mid].provenance.created_by
                node(f"agent:{author}", "agent", label=author)
                edge(f"agent:{author}", f"memory:{mid}", "authored", "recorded", seq=seq)
                if late:
                    touched |= {f"agent:{author}", f"memory:{mid}"}
        elif e.type == EventType.EXPOSURE_DECIDED:
            mid = p.get("memory_id")
            if mid in mine and p.get("exposed") and e.agent_id:
                node(f"agent:{e.agent_id}", "agent", label=e.agent_id)
                edge(f"memory:{mid}", f"agent:{e.agent_id}", "exposed_to", "recorded", seq=seq)
                if late:
                    touched |= {f"agent:{e.agent_id}", f"memory:{mid}"}
        elif e.type in (EventType.CONTEXT_BUILT, EventType.ACTION_GATED):
            ids = ([i.get("id") for i in p.get("selected") or [] if i.get("kind") == "memory"]
                   if e.type == EventType.CONTEXT_BUILT
                   else [str(m) for m, _ in p.get("evidence") or []])
            ids = [i for i in ids if i in mine]
            tenant = p.get("tenant_id")
            if not ids or (tenant is not None and tenant != tenant_id):
                continue
            did = (f"decision:{p.get('receipt_id')}" if e.type == EventType.CONTEXT_BUILT
                   else f"decision:action:{seq}")
            node(did, "decision", decision_kind=("context" if e.type == EventType.CONTEXT_BUILT
                                                 else "action"),
                 seq=seq, policy_id=p.get("policy_id"),
                 allowed=p.get("allowed") if e.type == EventType.ACTION_GATED else None)
            if e.agent_id:
                node(f"agent:{e.agent_id}", "agent", label=e.agent_id)
                edge(did, f"agent:{e.agent_id}", "decided_by", "recorded", seq=seq)
            for mid in ids:
                edge(f"memory:{mid}", did, "used_in", "recorded", seq=seq)
                if e.type == EventType.CONTEXT_BUILT and e.agent_id:
                    edge(f"memory:{mid}", f"agent:{e.agent_id}", "exposed_to", "recorded",
                         seq=seq)
            if late:
                touched |= {did, *(f"memory:{m}" for m in ids)}
        elif e.type == EventType.COPY_RECOGNISED:
            a, b = p.get("original_memory_id"), p.get("memory_id")
            if a in mine and b in mine:
                edge(f"memory:{b}", f"memory:{a}", "copy_of", "recorded", seq=seq)
                if late:
                    touched |= {f"memory:{a}", f"memory:{b}"}
        elif e.type == EventType.MEMORY_SHARED:
            mid = p.get("memory_id")
            if mid in mine:
                store = f"store:{p.get('recipient_store_id')}"
                node(store, "external", label=str(p.get("recipient_store_id")),
                     beyond="what this store recorded")
                edge(f"memory:{mid}", store, "shared_with", "recorded", seq=seq)
                edge(store, store, "onward_use", "unknown", seq=seq)
                if late:
                    touched |= {store, f"memory:{mid}"}
        elif e.type == EventType.CONFLICT_DETECTED:
            ids = [i for i in p.get("memory_ids") or [] if i in mine]
            for i in ids:
                conflicts.setdefault(i, set()).update(x for x in ids if x != i)
            if late:
                touched |= {f"memory:{i}" for i in ids}
        elif late:
            mid = _memory_id(p)
            if mid in mine:
                touched.add(f"memory:{mid}")

    now = fabric.now()
    roots: dict[str, str] = {}
    for mid, m in mine.items():
        root = fabric.source_root(mid)
        roots[mid] = root
        copy_of = state.copy_of.get(mid)
        label = mid
        if include_labels:
            from .observability.control import _safe, _short
            label = _short(_safe(fabric, mid), 60)
        stale = m.valid_to is not None and now >= m.valid_to
        node(f"memory:{mid}", "memory", label=label, lifecycle=m.lifecycle_state.value,
             author=m.provenance.created_by, scope=m.scope.value, version=m.version,
             origin_root=root, is_copy=copy_of is not None or bool(m.provenance.parents),
             stale=stale, conflicts=sorted(conflicts.get(mid, ())),
             created_at=m.created_at)
        node(f"source:{root}", "source", label=root,
             author=mine[root].provenance.created_by if root in mine else None)
        edge(f"memory:{mid}", f"source:{root}", "originates_from", "recorded")
        for parent, _ in m.provenance.parents:
            if parent in mine:
                edge(f"memory:{mid}", f"memory:{parent}", "derived_from", "recorded")
    if gateway_db is not None:
        from .gateway.serving import provider_coverage

        coverage = provider_coverage(gateway_db, sorted(mine))
        for copy in coverage["provider_copies"]:
            if copy.get("tenant") not in (None, tenant_id):
                continue
            ns = f"provider:{copy['namespace']}"
            node(ns, "provider", label=str(copy["namespace"]),
                 beyond="the provider's own readers are not observed")
            edge(f"memory:{copy['memory_id']}", ns, "delivered_to", "recorded")
            edge(ns, ns, "onward_use", "unknown")
        for item in coverage["unresolved_deliveries"]:
            ns = f"provider:{item['namespace']}"
            node(ns, "provider", label=str(item["namespace"]),
                 beyond="the provider's own readers are not observed")
            edge(f"memory:{item['memory_id']}", ns, f"delivery_{item['state']}", "unknown")
    # Independent origins per claim: memories with the same claim value from distinct roots.
    for mid in mine:
        n = nodes[f"memory:{mid}"]
        n["independent_origins"] = 1
    _independent(fabric, mine, roots, nodes)

    # Permission edges: agents known in this tenant who may read a memory now.
    agents = sorted(n["label"] for n in nodes.values() if n["kind"] == "agent")
    for mid, m in mine.items():
        if m.lifecycle_state not in EXPOSABLE_STATES:
            continue
        for agent in agents:
            if visible_to(m, agent, state) and (f"memory:{mid}", f"agent:{agent}",
                                                "exposed_to") not in edges:
                edge(f"memory:{mid}", f"agent:{agent}", "may_read", "permission")

    node_list = sorted(nodes.values(), key=lambda n: (n["kind"], n["id"]))
    edge_list = sorted(edges.values(), key=lambda e: (e["kind"], e["from"], e["to"]))
    if since_revision is not None:
        node_list = [n for n in node_list if n["id"] in touched]
        edge_list = [e for e in edge_list if e["from"] in touched or e["to"] in touched]
    unresolved = [n["id"] for n in node_list if n["kind"] == "decision"
                  and n.get("decision_kind") == "action" and n.get("allowed") is False]
    return {
        "schema": SCHEMA,
        "tenant_id": tenant_id,
        "revision": revision,
        "since_revision": since_revision,
        "nodes": node_list,
        "edges": edge_list,
        "summary": {
            "memories": sum(1 for n in node_list if n["kind"] == "memory"),
            "agents": sum(1 for n in node_list if n["kind"] == "agent"),
            "decisions": sum(1 for n in node_list if n["kind"] == "decision"),
            "copies": sum(1 for n in node_list if n.get("is_copy")),
            "stale": sum(1 for n in node_list if n.get("stale")),
            "in_conflict": sum(1 for n in node_list if n.get("conflicts")),
            "refused_actions": len(unresolved),
            "left_this_store": sum(1 for n in node_list if n["kind"] in ("external",
                                                                           "provider")),
        },
        "knowledge_note": ("exposed_to means placed in the agent's context; may_read means "
                           "permitted, not seen; nothing here describes a model's internal "
                           "state"),
    }


def _independent(fabric: "MemoryFabric", mine: dict[str, Any], roots: dict[str, str],
                 nodes: dict[str, dict[str, Any]]) -> None:
    from .conflicts import claim

    groups: dict[tuple[Any, ...], set[str]] = {}
    members: dict[tuple[Any, ...], list[str]] = {}
    for mid, m in mine.items():
        if m.lifecycle_state not in EXPOSABLE_STATES or mid in fabric.state.erased:
            continue
        try:
            ids, _, values = claim(fabric._unseal_content(m.content, mid, m.version))
        except Exception:  # noqa: BLE001 - unreadable content has no claim
            continue
        if not ids or not values:
            continue
        key = (tuple(sorted(ids)), tuple(sorted(values)))
        groups.setdefault(key, set()).add(roots[mid])
        members.setdefault(key, []).append(mid)
    for key, ms in members.items():
        for mid in ms:
            nodes[f"memory:{mid}"]["independent_origins"] = len(groups[key])


def page(result: dict[str, Any], *, view: str = "memory", page_no: int = 1,
         page_size: int = 100, query: str = "", lifecycle: str | None = None,
         policy_id: str | None = None) -> dict[str, Any]:
    """One page of nodes of one kind, filtered, with the edges among them."""
    if view not in VIEWS:
        raise MapRefused(f"view must be one of {VIEWS}")
    if not 1 <= page_size <= MAX_PAGE or page_no < 1:
        raise MapRefused(f"page_size must be 1..{MAX_PAGE} and page at least 1")
    q = query.strip().lower()
    rows = [n for n in result["nodes"] if n["kind"] == view
            and (not q or q in n["id"].lower() or q in str(n.get("label", "")).lower()
                 or q in str(n.get("author", "")).lower())
            and (lifecycle is None or n.get("lifecycle") == lifecycle)
            and (policy_id is None or n.get("policy_id") == policy_id)]
    start = (page_no - 1) * page_size
    chosen = rows[start:start + page_size]
    ids = {n["id"] for n in chosen}
    return {"schema": SCHEMA, "tenant_id": result["tenant_id"], "revision": result["revision"],
            "view": view, "page": page_no, "page_size": page_size, "total": len(rows),
            "nodes": chosen,
            "edges": [e for e in result["edges"] if e["from"] in ids or e["to"] in ids],
            "summary": result["summary"], "knowledge_note": result["knowledge_note"]}


def neighbours(result: dict[str, Any], node_id: str, depth: int = 1,
               limit: int = 100) -> dict[str, Any]:
    """Bounded drill-down around one node."""
    if not 1 <= depth <= MAX_DEPTH or not 1 <= limit <= MAX_NEIGHBOURS:
        raise MapRefused(f"depth must be 1..{MAX_DEPTH} and limit 1..{MAX_NEIGHBOURS}")
    known = {n["id"]: n for n in result["nodes"]}
    if node_id not in known:
        raise MapRefused(f"no node {node_id} in this tenant's map")
    adj: dict[str, list[dict[str, Any]]] = {}
    for e in result["edges"]:
        adj.setdefault(e["from"], []).append(e)
        adj.setdefault(e["to"], []).append(e)
    seen = {node_id}
    frontier = [node_id]
    out_edges: list[dict[str, Any]] = []
    truncated = False
    for _ in range(depth):
        nxt = []
        for nid in frontier:
            for e in adj.get(nid, ()):
                other = e["to"] if e["from"] == nid else e["from"]
                if e not in out_edges:
                    out_edges.append(e)
                if other not in seen:
                    if len(seen) >= limit:
                        truncated = True
                        continue
                    seen.add(other)
                    nxt.append(other)
        frontier = nxt
    return {"schema": SCHEMA, "centre": node_id, "depth": depth, "truncated": truncated,
            "nodes": [known[i] for i in sorted(seen) if i in known],
            "edges": [e for e in out_edges if e["from"] in seen and e["to"] in seen]}


def answer(result: dict[str, Any], memory_id: str) -> dict[str, Any]:
    """The four operator questions about one memory, from recorded evidence only."""
    nid = f"memory:{memory_id}"
    known = {n["id"]: n for n in result["nodes"]}
    if nid not in known:
        raise MapRefused(f"no memory {memory_id} in this tenant's map")
    n = known[nid]
    edges = result["edges"]
    return {
        "memory": n,
        "who_was_exposed": sorted({e["to"] for e in edges if e["from"] == nid
                                   and e["kind"] == "exposed_to"}),
        "who_may_read_but_no_exposure_recorded": sorted(
            {e["to"] for e in edges if e["from"] == nid and e["kind"] == "may_read"}),
        "where_it_came_from": {"origin_root": n["origin_root"],
                               "derived_from": sorted(e["to"].removeprefix("memory:")
                                                      for e in edges if e["from"] == nid
                                                      and e["kind"] == "derived_from"),
                               "copy_of": sorted(e["to"].removeprefix("memory:")
                                                 for e in edges if e["from"] == nid
                                                 and e["kind"] == "copy_of"),
                               "independent_origins": n.get("independent_origins", 1)},
        "decisions_that_used_it": sorted({e["to"] for e in edges if e["from"] == nid
                                          and e["kind"] == "used_in"}),
        "left_this_store_unknown_after": sorted({e["to"] for e in edges if e["from"] == nid
                                                 and e["kind"] == "shared_with"}),
        "needs_review": bool(n.get("conflicts") or n.get("stale")
                             or n["lifecycle"] not in {s.value for s in EXPOSABLE_STATES}),
    }


def export(result: dict[str, Any]) -> dict[str, Any]:
    """A redacted export: ids and structure only; labels other than ids are dropped."""
    nodes = [{k: v for k, v in n.items() if k != "label"} for n in result["nodes"]]
    body = {**result, "nodes": nodes, "redacted": "labels removed; ids, kinds and edges kept"}
    body["export_digest"] = hashlib.sha256(json.dumps(
        body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    return body


def ids_in(result: dict[str, Any]) -> Iterable[str]:
    """Every id the result mentions (for leakage checks)."""
    for n in result["nodes"]:
        yield n["id"]
    for e in result["edges"]:
        yield e["from"]
        yield e["to"]


__all__ = ["SCHEMA", "MapRefused", "build", "page", "neighbours", "answer", "export", "ids_in"]
