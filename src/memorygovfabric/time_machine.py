"""Decision time machine: what a recorded decision rested on, then and now.

A **decision point** is a recorded event at which memory reached an agent or
an action: a context bundle (`ContextBuilt`, with its receipt) or a gated
action (`ActionGated`). `reconstruct` rebuilds one from the event log alone:

- **three clocks, kept apart.** *Ingestion* is the log sequence number, the
  only authoritative order. *Event time* is the timestamp the writer recorded,
  which can be skewed or late. *Valid time* is the window each memory claims
  to be true over. Events that were recorded after the decision but carry an
  earlier timestamp are listed as `late_events`: the decision could not have
  seen them, whatever their timestamp says.
- **available, exposed, omitted.** *Available* is what the agent could have
  been shown at that log position, by the same visibility rule retrieval
  uses. *Exposed* is what the receipt or the gate recorded. *Omitted* is what
  was recorded as left out, with its reason code. The query is never stored
  (only its digest), so *why* an available memory was not a candidate is not
  reconstructable, and the report says so rather than guessing.
- **policy, authorization and outcome**, as recorded: the policy id, the
  gate's decision and reason codes, the grant, and the executed outcome if an
  execution with the same binding was recorded.
- **replay completeness.** Every exposed memory version must exist in the
  replayed state with readable content. Its content digest goes into an input
  digest. A crypto-erased or missing input makes the decision
  `NON_REPLAYABLE`; nothing is invented to fill the gap and erased content is
  never returned.

`compare` sets the decision beside the store now and names each recorded
dependency that changed, with the event that changed it. `counterfactual` asks
one labelled hypothetical question in isolation: with today's lifecycle and
versions applied to the same exposed evidence, which of it would still be
admissible? It writes nothing, calls no tool, and runs no decision model.

**What is never reconstructed:** the model's reasoning. A receipt records what
an agent was given, not what it thought. Every report carries
`unknown: ["model_reasoning", ...]` so nobody reads a reconstruction as an
explanation of a model.
"""

from __future__ import annotations

__stability__ = "experimental"

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .events import Event, EventType
from .model import BLOCKED_STATES, EXPOSABLE_STATES, visible_to

if TYPE_CHECKING:  # pragma: no cover
    from .fabric import MemoryFabric

SCHEMA = "memory-fabric.time-machine/1"
REPLAYABLE = "REPLAYABLE"
NON_REPLAYABLE = "NON_REPLAYABLE"
DECISION_TYPES = (EventType.CONTEXT_BUILT, EventType.ACTION_GATED)
MAX_AVAILABLE = 200
UNKNOWN = ("model_reasoning", "candidate_relevance_without_query")
HYPOTHETICAL = "HYPOTHETICAL: simulated on recorded state; not what happened"

# Event types that change what a memory says or whether it may be used.
_CHANGES = (EventType.MEMORY_VERSIONED, EventType.LIFECYCLE_CHANGED,
            EventType.RETRACTION_APPLIED, EventType.CONTENT_ERASED,
            EventType.SCOPE_CHANGED, EventType.SOURCE_DISCREDITED)


class DecisionNotFound(LookupError):
    """No decision point with this reference is visible to the caller's tenant."""


@dataclass(frozen=True)
class DecisionPoint:
    ref: str
    kind: str
    seq: int
    event_time_ms: int
    agent_id: str
    tenant_id: str | None

    def to_json(self) -> dict[str, Any]:
        return {"ref": self.ref, "kind": self.kind, "seq": self.seq,
                "event_time_ms": self.event_time_ms, "agent_id": self.agent_id,
                "tenant_id": self.tenant_id}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _point(event: Event, fabric: "MemoryFabric | None" = None) -> DecisionPoint:
    p = event.payload
    if event.type == EventType.CONTEXT_BUILT:
        return DecisionPoint(str(p.get("receipt_id")), "context", int(event.seq or 0),
                             int(event.ts), str(event.agent_id or p.get("agent_id") or ""),
                             p.get("tenant_id"))
    tenant = p.get("tenant_id")
    if tenant is None and fabric is not None:
        # An action recorded without a tenant belongs to the tenant of its evidence.
        owners = {fabric.state.memories[str(m)].tenant_id for m, _ in p.get("evidence") or []
                  if str(m) in fabric.state.memories}
        tenant = owners.pop() if len(owners) == 1 else None
    return DecisionPoint(f"action:{event.seq}", "action", int(event.seq or 0), int(event.ts),
                         str(event.agent_id or ""), tenant)


def _refresh(fabric: "MemoryFabric") -> None:
    if callable(getattr(fabric, "refresh", None)):
        fabric.refresh()


def decisions(fabric: "MemoryFabric", tenant_id: str, *, agent_id: str | None = None,
              since_seq: int = 0, until_seq: int | None = None) -> list[DecisionPoint]:
    """Recorded decision points in one tenant, in log order."""
    _refresh(fabric)
    out = []
    for event in fabric.log.read_types(DECISION_TYPES):
        point = _point(event, fabric)
        if point.tenant_id != tenant_id or point.seq <= since_seq:
            continue
        if until_seq is not None and point.seq > until_seq:
            continue
        if agent_id is not None and point.agent_id != agent_id:
            continue
        out.append(point)
    return out


def _find(fabric: "MemoryFabric", ref: str, tenant_id: str) -> Event:
    _refresh(fabric)
    for event in fabric.log.read_types(DECISION_TYPES):
        point = _point(event, fabric)
        if point.ref == ref or event.event_id == ref:
            if point.tenant_id != tenant_id:
                break  # Same answer as absent: existence is not disclosed across tenants.
            return event
    raise DecisionNotFound(ref)


def _replay(fabric: "MemoryFabric", seq: int) -> Any:
    from .incident import replay_until
    return replay_until(fabric, seq)


def _exposed(event: Event) -> list[dict[str, Any]]:
    p = event.payload
    if event.type == EventType.CONTEXT_BUILT:
        out = []
        for item in p.get("selected") or []:
            if item.get("kind") == "memory":
                out.append({"memory_id": item["id"], "version": item.get("version"),
                            "via": "memory"})
            for source in item.get("expanded_sources") or []:
                memory_id, _, version = str(source).partition("@v")
                out.append({"memory_id": memory_id,
                            "version": int(version) if version.isdigit() else None,
                            "via": item.get("kind", "summary")})
        return out
    return [{"memory_id": str(m), "version": int(v), "via": "action_evidence"}
            for m, v in p.get("evidence") or []]


def _omitted(event: Event) -> list[dict[str, Any]]:
    p = event.payload
    if event.type == EventType.CONTEXT_BUILT:
        return [dict(item) for item in p.get("excluded") or []]
    out: list[dict[str, Any]] = [{"missing_evidence_set": list(s), "reason": "MISSING_EVIDENCE"}
                                 for s in p.get("missing_evidence_sets") or []]
    out += [{**dict(d), "reason": "DISPUTED"} for d in p.get("disputed_claims") or []]
    return out


def _read(fabric: "MemoryFabric", memory: Any) -> str | None:
    if memory is None or memory.id in fabric.state.erased or not isinstance(memory.content, str):
        return None
    try:
        return fabric._unseal_content(memory.content, memory.id, memory.version)
    except Exception:  # noqa: BLE001 - unreadable content is reported as absent, never guessed
        return None


def _outcome(fabric: "MemoryFabric", event: Event) -> dict[str, Any] | None:
    if event.type != EventType.ACTION_GATED:
        return None
    binding = event.payload.get("binding")
    if not binding:
        return {"status": "not_linked", "detail": "the gate recorded no binding to match an execution"}
    for later in fabric.log.read_types([EventType.ACTION_EXECUTED]):
        if later.seq is not None and later.seq > (event.seq or 0) \
                and later.payload.get("binding") == binding:
            return {"status": "recorded", "seq": later.seq,
                    "outcome": later.payload.get("outcome"),
                    "fenced": later.payload.get("fenced")}
    return {"status": "not_recorded"}


def _clocks(fabric: "MemoryFabric", event: Event) -> dict[str, Any]:
    seq, ts = int(event.seq or 0), int(event.ts)
    late: list[dict[str, Any]] = []
    skew_before = 0
    last_ts: int | None = None
    regressions = 0
    for e in fabric.log.read():
        if e.seq is None:
            continue
        if last_ts is not None and e.ts < last_ts:
            regressions += 1
        last_ts = e.ts if last_ts is None else max(last_ts, e.ts)
        if e.seq < seq and e.ts > ts:
            skew_before = max(skew_before, e.ts - ts)
        elif e.seq > seq and e.ts < ts and len(late) < 50:
            late.append({"seq": e.seq, "type": e.type, "event_time_ms": e.ts,
                         "earlier_by_ms": ts - e.ts})
    return {"ingestion_seq": seq, "event_time_ms": ts,
            "order": "log sequence (event times are as recorded and may be skewed)",
            "max_skew_before_ms": skew_before, "timestamp_regressions_in_log": regressions,
            "late_events": late}


def reconstruct(fabric: "MemoryFabric", ref: str, *, tenant_id: str) -> dict[str, Any]:
    """Rebuild one decision point from the log. Never writes; never returns content."""
    event = _find(fabric, ref, tenant_id)
    point = _point(event, fabric)
    state = _replay(fabric, point.seq)
    p = event.payload

    exposed, missing, inputs = [], [], []
    for item in _exposed(event):
        memory = state.memories.get(item["memory_id"])
        problem = None
        if memory is None:
            problem = "MISSING_AT_DECISION"
        elif item["version"] is not None and memory.version != item["version"]:
            problem = "VERSION_NOT_IN_REPLAY"
        elif item["memory_id"] in fabric.state.erased:
            problem = "ERASED"
        text = None if problem else _read(fabric, memory)
        if problem is None and text is None:
            problem = "CONTENT_UNREADABLE"
        content_sha = _sha(text) if text is not None else None
        exposed.append({
            **item,
            "lifecycle_then": memory.lifecycle_state.value if memory else None,
            "valid_from": getattr(memory, "valid_from", None),
            "valid_to": getattr(memory, "valid_to", None),
            "valid_at_decision": (memory.applies_at(point.event_time_ms) if memory else None),
            "content_sha256": content_sha,
            "replay": problem or "OK",
        })
        if problem:
            missing.append({"memory_id": item["memory_id"], "version": item["version"],
                            "reason": problem})
        inputs.append([item["memory_id"], item["version"], content_sha])

    available = []
    for m in sorted(state.memories.values(), key=lambda x: x.id):
        if (m.tenant_id == tenant_id and m.lifecycle_state in EXPOSABLE_STATES
                and m.lifecycle_state not in BLOCKED_STATES
                and visible_to(m, point.agent_id, state)):
            available.append({"memory_id": m.id, "version": m.version,
                              "lifecycle": m.lifecycle_state.value})
    truncated = len(available) > MAX_AVAILABLE

    authorization = None
    if event.type == EventType.ACTION_GATED:
        authorization = {"tool": p.get("tool"), "allowed": bool(p.get("allowed")),
                         "reason_codes": list(p.get("reason_codes") or []),
                         "grant_id": p.get("grant_id"), "binding": p.get("binding"),
                         "required_checks": list(p.get("required_checks") or []),
                         "certificate_digest": p.get("certificate_digest")}
    chain = getattr(fabric.log, "chain", None)
    chain_digest = None
    if chain is not None and callable(getattr(chain, "digest_at", None)):
        try:
            chain_digest = chain.digest_at(point.seq)
        except Exception:  # noqa: BLE001 - a log without a chain still reconstructs
            chain_digest = None
    schema_versions = sorted({e.schema_version for e in fabric.log.read()
                              if e.seq is not None and e.seq <= point.seq})
    report = {
        "schema": SCHEMA,
        "decision": point.to_json(),
        "clocks": _clocks(fabric, event),
        "policy_id": p.get("policy_id"),
        "request_digest": p.get("request_digest"),
        "exposed": exposed,
        "omitted": _omitted(event),
        "available": available[:MAX_AVAILABLE],
        "available_truncated": truncated,
        "authorization": authorization,
        "outcome": _outcome(fabric, event),
        "replay": {
            "status": NON_REPLAYABLE if missing else REPLAYABLE,
            "missing": missing,
            "input_digest": _sha(_canonical(inputs)),
            "log_chain_digest": chain_digest,
            "schema_versions": schema_versions,
        },
        "unknown": list(UNKNOWN),
    }
    return report


def _memory_id(event: Event) -> str | None:
    p = event.payload
    if p.get("memory_id"):
        return str(p["memory_id"])
    memory = p.get("memory")
    return str(memory["id"]) if isinstance(memory, dict) and memory.get("id") else None


def _changes_after(fabric: "MemoryFabric", seq: int, ids: set[str]) -> list[dict[str, Any]]:
    out = []
    for e in fabric.log.read_types(_CHANGES):
        if e.seq is None or e.seq <= seq:
            continue
        memory_id = _memory_id(e)
        if memory_id in ids:
            out.append({"seq": e.seq, "type": e.type, "memory_id": memory_id,
                        "event_time_ms": e.ts,
                        "to": e.payload.get("to_state") or e.payload.get("to"),
                        "basis": e.payload.get("basis")})
    return out


def compare(fabric: "MemoryFabric", ref: str, *, tenant_id: str,
            current_policy_id: str | None = None) -> dict[str, Any]:
    """The decision then beside the store now, with each changed dependency named."""
    then = reconstruct(fabric, ref, tenant_id=tenant_id)
    now = fabric.state.memories
    ids = {e["memory_id"] for e in then["exposed"]}
    rows = []
    for e in then["exposed"]:
        current = now.get(e["memory_id"])
        changed = []
        if current is None:
            changed.append("absent now")
        else:
            if e["version"] is not None and current.version != e["version"]:
                changed.append(f"revised v{e['version']} -> v{current.version}")
            if current.lifecycle_state.value != e["lifecycle_then"]:
                changed.append(f"{e['lifecycle_then']} -> {current.lifecycle_state.value}")
            if e["memory_id"] in fabric.state.erased:
                changed.append("content erased")
        rows.append({"memory_id": e["memory_id"], "version_then": e["version"],
                     "version_now": current.version if current else None,
                     "lifecycle_then": e["lifecycle_then"],
                     "lifecycle_now": current.lifecycle_state.value if current else None,
                     "changed": changed})
    policy = {"then": then["policy_id"], "now": current_policy_id,
              "changed": (None if current_policy_id is None
                          else current_policy_id != then["policy_id"])}
    return {"schema": SCHEMA, "decision": then["decision"], "evidence": rows,
            "policy": policy,
            "dependency_changes": _changes_after(fabric, then["decision"]["seq"], ids),
            "replay": then["replay"]["status"]}


def counterfactual(fabric: "MemoryFabric", ref: str, *, tenant_id: str) -> dict[str, Any]:
    """Would the same exposed evidence be admissible with today's state? Hypothetical, isolated."""
    from .enforcement import RiskLevel

    then = reconstruct(fabric, ref, tenant_id=tenant_id)
    head = fabric.log.head_seq
    agent = then["decision"]["agent_id"]
    rows = []
    for e in then["exposed"]:
        current = fabric.state.memories.get(e["memory_id"])
        usable = False
        if current is not None:
            usable = fabric.use(e["memory_id"], agent_id=agent, tenant_id=tenant_id,
                                risk=RiskLevel.LOW, audit=False).usable
        rows.append({"memory_id": e["memory_id"], "version_then": e["version"],
                     "admissible_now": bool(usable),
                     "same_version_now": bool(current and current.version == e["version"])})
    if fabric.log.head_seq != head:  # pragma: no cover - guarded invariant
        raise RuntimeError("counterfactual wrote to the log")
    withheld = [r["memory_id"] for r in rows if not r["admissible_now"]]
    return {"schema": SCHEMA, "kind": "counterfactual", "label": HYPOTHETICAL,
            "decision": then["decision"], "evidence": rows,
            "would_withhold": withheld,
            "decision_model": "none (CDM is advisory and is not run here)",
            "side_effects": "none: no event written, no tool called"}


def timeline(fabric: "MemoryFabric", tenant_id: str, *, memory_id: str | None = None,
             since_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
    """Decision points and memory changes in log order, for one tenant."""
    _refresh(fabric)
    tenant_ids = {m.id for m in fabric.state.memories.values() if m.tenant_id == tenant_id}
    out: list[dict[str, Any]] = []
    for e in fabric.log.read(since_seq=since_seq):
        if len(out) >= limit:
            break
        if e.type in DECISION_TYPES:
            point = _point(e, fabric)
            if point.tenant_id != tenant_id:
                continue
            if memory_id is not None and memory_id not in {x["memory_id"] for x in _exposed(e)}:
                continue
            out.append({"seq": point.seq, "event_time_ms": point.event_time_ms,
                        "kind": point.kind, "ref": point.ref, "agent_id": point.agent_id})
        elif e.type in _CHANGES or e.type == EventType.MEMORY_CREATED:
            mid = _memory_id(e)
            if mid not in tenant_ids or (memory_id is not None and mid != memory_id):
                continue
            out.append({"seq": e.seq, "event_time_ms": e.ts, "kind": "change",
                        "type": e.type, "memory_id": mid})
    return out


def export(fabric: "MemoryFabric", ref: str, *, tenant_id: str, viewer: str,
           include_content: bool = False) -> dict[str, Any]:
    """A redacted, digest-bound evidence export for one decision.

    Content is included only on request, only for versions the viewer may read
    now, and never for erased memories. Everything else is ids, versions and
    digests.
    """
    report = reconstruct(fabric, ref, tenant_id=tenant_id)
    if include_content:
        for item in report["exposed"]:
            current = fabric.state.memories.get(item["memory_id"])
            item["content"] = None
            item["content_redacted"] = "not requested"
            if (current is not None and item["replay"] == "OK"
                    and current.version == item["version"]
                    and visible_to(current, viewer, fabric.state)):
                item["content"] = _read(fabric, current)
                item["content_redacted"] = None if item["content"] is not None else "unreadable"
            else:
                item["content_redacted"] = "not visible to viewer, revised or erased"
    body = {**report, "exported_for": viewer, "content_included": include_content}
    body["export_digest"] = _sha(_canonical(body))
    return body


__all__ = ["SCHEMA", "REPLAYABLE", "NON_REPLAYABLE", "HYPOTHETICAL", "DecisionPoint",
           "DecisionNotFound", "decisions", "reconstruct", "compare", "counterfactual",
           "timeline", "export"]

