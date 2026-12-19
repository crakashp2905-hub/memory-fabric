"""Control Center views for blast radius and incidents: read-only, content-free.

Blast radius (checklist §4.9): the impact of withdrawing one memory, its graph
with filters by edge kind and confidence, evidence on every edge, a review
queue ordered by what most needs a person, and a redacted export.

Incidents (§5.12): every incident with its state, a timeline built from the
log, notes, the approval queue (what is waiting on a person, and the command
that does it), metrics and the redacted evidence export.

Nothing here writes. Each queue item carries the CLI command that acts on it,
which needs the operator's own credentials. Nothing here returns memory content.
Impacts, edges and incident records hold ids, versions, actors and timestamps,
and the tests hold that a memory's text never appears in any view.
"""

from __future__ import annotations

__stability__ = "experimental"

import re
from typing import TYPE_CHECKING, Any, Iterable

from ..blast_radius import CONFIDENCE, EDGE_KINDS, NodeRef, build, impact

if TYPE_CHECKING:  # pragma: no cover
    from ..fabric import MemoryFabric

INCIDENT_ID = re.compile(r"^inc_[0-9a-f]{20}$")
_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _filter(values: Iterable[str] | None, allowed: tuple[str, ...], what: str) -> set[str] | None:
    if values is None:
        return None
    chosen = {v for v in values if v}
    bad = chosen - set(allowed)
    if bad:
        raise ValueError(f"unknown {what}: {', '.join(sorted(bad))}")
    return chosen or None


def review_queue(result: dict[str, Any]) -> list[dict[str, Any]]:
    """What a person should look at, most consequential first.

    Executed actions first (an external effect the store cannot reverse), then
    decisions that recorded reliance, records that the correction would contest,
    agents that cited it, pending actions and peers, agents only exposed, and
    last the unknowns, which are listed so they are not mistaken for "none".
    """
    a, p = result["affected"], result["potentially_affected"]
    mid = result["memory_id"]
    items: list[dict[str, Any]] = []

    def add(priority: int, kind: str, ident: str, why: str, action: str) -> None:
        items.append({"priority": priority, "kind": kind, "id": ident, "why": why,
                      "action": action})

    for key in a["actions_executed"]:
        add(1, "action executed", key, "an external effect was executed on this evidence; the "
            "store cannot reverse it", f"memorygovfabric --db STORE audit {mid}")
    for d in a["decisions"]:
        add(1, "decision", d, "recorded reliance on this memory",
            f"memorygovfabric --db STORE audit {mid}")
    for r in a["records"]:
        add(2, "record", r, "derived from it; the correction would contest it",
            f"memorygovfabric --db STORE show {r}")
    for agent in a["agents_relied"]:
        add(2, "agent cited", agent, "cited it in an episode",
            "memorygovfabric --db STORE episodes")
    for key in p["actions_pending_reconciliation"]:
        add(2, "action pending", key, "outcome not reconciled",
            f"memorygovfabric --db STORE audit {mid}")
    for s in p["stores"]:
        add(3, "store", str(s["store_id"]), f"holds a copy (acknowledgement: "
            f"{s['acknowledgement']})", f"memorygovfabric --db STORE correct {mid} --status")
    for c in p.get("provider_copies", []):
        add(3, "provider copy", f"{c['namespace']}/{c['memory_id']}@{c['version']}",
            "a copy at an external memory provider", "memorygovfabric gateway reconcile --repair")
    for agent in p["agents_exposed_only"]:
        add(4, "agent exposed", agent, "placed in its context; use is not proven",
            f"memorygovfabric --db STORE audit {mid}")
    for r in p["records_related_by_similarity"]:
        add(5, "record similar", r, "related by similarity only; never counted as affected",
            f"memorygovfabric --db STORE show {r}")
    for u in result["unknown"]:
        add(6, "unknown", "", u, "")
    return items


def blast_view(fabric: "MemoryFabric", memory_id: str, *, kinds: Iterable[str] | None = None,
               confidence: Iterable[str] | None = None, max_nodes: int = 500,
               max_depth: int = 8, gateway_db: str | None = None) -> dict[str, Any]:
    """The impact, a filtered graph around the memory, and the review queue."""
    want_kinds = _filter(kinds, EDGE_KINDS, "edge kind")
    want_conf = _filter(confidence, CONFIDENCE, "confidence")
    result = impact(fabric, memory_id, gateway_db=gateway_db)
    graph = build(fabric)
    memory = fabric.state.memories[memory_id]
    root = NodeRef(str(fabric.store_id), memory.tenant_id, "memory", memory_id)
    walk = graph.traverse(root, max_depth=max_depth, max_nodes=max_nodes, kinds=want_kinds,
                          confidence=want_conf)
    nodes = []
    for key, depth in walk.nodes:
        kind, ident = key.rsplit("/", 1)[1].split(":", 1)
        state = (fabric.state.memories[ident].lifecycle_state.value
                 if kind == "memory" and ident in fabric.state.memories else None)
        nodes.append({"key": key, "kind": kind, "id": ident, "depth": depth, "state": state})
    return {"memory_id": memory_id, "impact": result,
            "graph": {"nodes": nodes,
                      "edges": [e.to_json() for e in walk.edges],
                      "cycle_edges": [e.to_json() for e in walk.cycle_edges],
                      "truncated": walk.truncated,
                      "filters": {"kinds": sorted(want_kinds) if want_kinds else list(EDGE_KINDS),
                                  "confidence": sorted(want_conf) if want_conf
                                  else list(CONFIDENCE)},
                      "budget": {"max_nodes": max_nodes, "max_depth": max_depth}},
            "queue": review_queue(result)}


def blast_export(fabric: "MemoryFabric", memory_id: str, *,
                 gateway_db: str | None = None) -> dict[str, Any]:
    """The impact as a redacted evidence document: ids, versions and reasons, never text."""
    result = impact(fabric, memory_id, gateway_db=gateway_db)
    return {"schema": "memory-fabric.blast-radius-export.v1", "store_id": fabric.store_id,
            "redacted": True, "impact": result, "review_queue": review_queue(result),
            "caveat": result["caveat"]}


def incident_id(raw: str) -> str:
    if not INCIDENT_ID.match(raw):
        raise ValueError("malformed incident id")
    return raw


def _approvals(fabric: "MemoryFabric", inc: Any) -> list[dict[str, Any]]:
    """What this incident is waiting on a person for, with the command that does it."""
    from ..incidents import (CONTAINED, CORRECTING, DETECTED, INVESTIGATING, MASS_LIMIT,
                             RECOVERING, VERIFIED)

    i = inc.incident_id
    state = fabric.state
    out: list[dict[str, Any]] = []
    if inc.state == DETECTED:
        out.append({"needs": "investigation", "who": "an operator",
                    "action": f"memorygovfabric --db STORE incidents investigate {i} --actor YOU"})
    elif inc.state == INVESTIGATING:
        targets = [a["memory_id"] for a in inc.affected if a["memory_id"] in state.memories]
        authors = {state.memories[m].provenance.created_by for m in targets}
        second = len(targets) > MASS_LIMIT or len(authors) > 1
        out.append({"needs": "containment approval by a second principal" if second
                    else "containment",
                    "who": "a second operator" if second else "an operator",
                    "action": f"memorygovfabric --db STORE incidents contain {i} --actor YOU "
                              "--reason '...'" + (" --approved-by SECOND" if second else "")})
    elif inc.state in (CONTAINED, CORRECTING):
        out.append({"needs": "recovery: queue the affected decisions for re-evaluation",
                    "who": "an operator",
                    "action": f"memorygovfabric --db STORE incidents recover {i} --actor YOU"})
    elif inc.state == RECOVERING:
        out.append({"needs": "verification", "who": "an operator",
                    "action": f"memorygovfabric --db STORE incidents verify {i} --actor YOU"})
    elif inc.state == VERIFIED:
        out.append({"needs": "closure", "who": "the owner",
                    "action": f"memorygovfabric --db STORE incidents close {i} --actor YOU"})
    return out


def incidents_view(fabric: "MemoryFabric") -> dict[str, Any]:
    from ..incidents import CLOSED, IncidentLedger

    ledger = IncidentLedger(fabric)
    rows, queue = [], []
    for inc in ledger.all().values():
        waiting = _approvals(fabric, inc)
        rows.append({"incident_id": inc.incident_id, "state": inc.state,
                     "severity": inc.severity, "owner": inc.owner, "reporter": inc.reporter,
                     "opened_ts": inc.opened_ts, "tenant_id": inc.tenant_id,
                     "affected": len(inc.affected), "findings": len(inc.findings),
                     "notes": len(inc.notes), "last_change_ts": inc.history[-1]["ts"]})
        for item in waiting:
            queue.append({"incident_id": inc.incident_id, "severity": inc.severity,
                          "state": inc.state, **item})
    rows.sort(key=lambda r: (r["state"] == CLOSED, _SEVERITY_RANK.get(r["severity"], 9),
                             -r["opened_ts"]))
    queue.sort(key=lambda q: (_SEVERITY_RANK.get(q["severity"], 9), q["incident_id"]))
    return {"incidents": rows, "approval_queue": queue,
            "open": sum(1 for r in rows if r["state"] != CLOSED)}


def incident_detail(fabric: "MemoryFabric", raw_id: str) -> dict[str, Any]:
    from ..incidents import IncidentLedger

    ledger = IncidentLedger(fabric)
    inc = ledger.all().get(incident_id(raw_id))
    if inc is None:
        raise KeyError(raw_id)
    timeline = [{"ts": h["ts"], "seq": h.get("seq"), "change": h["change"],
                 "actor": h.get("actor"),
                 **{k: h[k] for k in ("from", "to", "reason", "step") if k in h}}
                for h in inc.history]
    for n in inc.notes:
        timeline.append({"ts": n["ts"], "change": "note", "actor": n["by"], "text": n["text"]})
    timeline.sort(key=lambda t: (t["ts"], t.get("seq") or 0))
    return {"incident": {k: v for k, v in inc.to_json().items() if k not in ("history",)},
            "timeline": timeline, "approvals": _approvals(fabric, inc),
            "metrics": ledger.metrics(inc.incident_id),
            "verification": ledger._verification(inc),
            "export": f"/api/incidents/{inc.incident_id}/export"}


def incident_export(fabric: "MemoryFabric", raw_id: str) -> dict[str, Any]:
    from ..incidents import IncidentLedger

    ledger = IncidentLedger(fabric)
    if incident_id(raw_id) not in ledger.all():
        raise KeyError(raw_id)
    return ledger.export(raw_id)
