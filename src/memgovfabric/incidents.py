"""Memory incidents: a durable lifecycle from finding to verified recovery (schema 0.20.0).

An incident is a projection of two additive events, ``IncidentOpened`` and
``IncidentChanged``, so it survives a crash, replays from the log, and its
history cannot be edited. The workflow reuses what already exists -- the blast
radius (`blast_radius.impact`), digest-checked correction (`correction.apply`),
recovery verification (`response.verify_recovery`) and the decision ledger --
and adds the parts a lifecycle needs:

    DETECTED -> INVESTIGATING -> CONTAINED -> CORRECTING -> RECOVERING -> VERIFIED -> CLOSED

- **Escalation** changes severity without changing state. **Reopen** returns a
  closed incident to INVESTIGATING. RECOVERING may go back to CORRECTING
  (partial recovery). DETECTED and INVESTIGATING may close as a false alarm,
  with a reason.
- **Deduplication** is by affected revision: a second finding about the same
  memory version joins the open incident as linked evidence rather than
  opening another, and is never dropped.
- **Containment** quarantines through `correction.apply` with the blast-radius
  digest the operator saw, so a stale preview is refused at execution. Above
  `MASS_LIMIT` memories, or across several authors, it needs an approval from
  a second principal, and it never takes more than `HARD_LIMIT` in one step.
- **Replacement evidence** is written as a *candidate*: it becomes usable only
  through the store's existing validation, never because a model proposed it.
- **Verification** reads current state. VERIFIED requires every contained
  memory to verify as contained and every peer to have acknowledged. CLOSED
  requires VERIFIED; nothing closes on its own. An executed external action is
  listed for review and never reported as reversed.

Steps carry a key, and their event id is derived from it, so a retried step
after a crash is recorded once.
"""

from __future__ import annotations

__stability__ = "beta"

import hashlib
import json
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable

from .events import Event, EventType

if TYPE_CHECKING:  # pragma: no cover
    from .fabric import MemoryFabric

INCIDENT_SCHEMA = "memory-fabric-incident/1"
DETECTED, INVESTIGATING, CONTAINED = "DETECTED", "INVESTIGATING", "CONTAINED"
CORRECTING, RECOVERING, VERIFIED, CLOSED = "CORRECTING", "RECOVERING", "VERIFIED", "CLOSED"
STATES = (DETECTED, INVESTIGATING, CONTAINED, CORRECTING, RECOVERING, VERIFIED, CLOSED)
TRANSITIONS: dict[str, frozenset[str]] = {
    DETECTED: frozenset({INVESTIGATING, CLOSED}),
    INVESTIGATING: frozenset({CONTAINED, CLOSED}),
    CONTAINED: frozenset({CORRECTING, RECOVERING}),
    CORRECTING: frozenset({RECOVERING}),
    RECOVERING: frozenset({VERIFIED, CORRECTING}),
    VERIFIED: frozenset({CLOSED, CORRECTING}),
    CLOSED: frozenset({INVESTIGATING}),
}
SEVERITIES = ("low", "medium", "high", "critical")
MASS_LIMIT = 5
"""Containing more memories than this, or memories by several authors, needs a second principal."""
HARD_LIMIT = 200
"""No single containment step withdraws more than this."""


class IncidentError(ValueError):
    """The operation is not legal for this incident now. Nothing was recorded."""


@dataclass
class Incident:
    incident_id: str
    tenant_id: str
    reporter: str
    trigger: dict[str, Any]
    severity: str
    owner: str
    opened_ts: int
    state: str = DETECTED
    affected: list[dict[str, Any]] = field(default_factory=list)
    """[{memory_id, version}] the incident is about."""
    findings: list[dict[str, Any]] = field(default_factory=list)
    """Every piece of evidence that opened or joined it; never deduplicated away."""
    history: list[dict[str, Any]] = field(default_factory=list)
    notes: list[dict[str, Any]] = field(default_factory=list)
    snapshot: dict[str, Any] | None = None
    """The blast radius recorded at investigation."""
    steps: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Completed step results by step key."""
    reconciled: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {"schema": INCIDENT_SCHEMA, **dict(self.__dict__)}


# --- events --------------------------------------------------------------------------

def _event_id(incident_id: str, key: str) -> str:
    return "incident_" + hashlib.sha256(f"{incident_id}\x00{key}".encode()).hexdigest()[:40]


def _now() -> int:
    return int(time.time() * 1000)


class IncidentLedger:
    """Incidents of one store, replayed from its log."""

    def __init__(self, fabric: "MemoryFabric", *, clock: Callable[[], int] = _now,
                 notify: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.fabric = fabric
        self.clock = clock
        self.notify = notify
        """Optional: called with each change, e.g. to post a webhook. Failures are recorded, not raised."""

    # --- reads -----------------------------------------------------------------

    def all(self) -> dict[str, Incident]:
        out: dict[str, Incident] = {}
        for event in self.fabric.log.read_types([EventType.INCIDENT_OPENED,
                                                 EventType.INCIDENT_CHANGED]):
            p = event.payload
            if event.type == EventType.INCIDENT_OPENED:
                out[p["incident_id"]] = Incident(
                    p["incident_id"], p["tenant_id"], p["reporter"], dict(p["trigger"]),
                    p["severity"], p["owner"], event.ts, affected=list(p["affected"]),
                    findings=list(p["findings"]),
                    history=[{"seq": event.seq, "ts": event.ts, "change": "opened",
                              "actor": p["reporter"], "to": DETECTED}])
                continue
            inc = out.get(p["incident_id"])
            if inc is None:
                continue
            change = p["change"]
            entry = {"seq": event.seq, "ts": event.ts, "change": change, "actor": event.agent_id,
                     **{k: p[k] for k in ("from", "to", "reason", "step") if k in p}}
            inc.history.append(entry)
            if change == "transition":
                inc.state = p["to"]
            elif change == "escalate":
                inc.severity = p["to"]
            elif change == "assign":
                inc.owner = p["to"]
            elif change == "link":
                inc.findings.append(p["finding"])
            elif change == "note":
                inc.notes.append({"ts": event.ts, "by": event.agent_id, "text": p["text"]})
            elif change == "snapshot":
                inc.snapshot = p["snapshot"]
            elif change == "step":
                inc.steps[p["step"]] = p["result"]
            elif change == "reconcile":
                inc.reconciled.append(p["item"])
        return out

    def get(self, incident_id: str) -> Incident:
        inc = self.all().get(incident_id)
        if inc is None:
            raise KeyError(incident_id)
        return inc

    # --- writes ----------------------------------------------------------------

    def _write(self, event: Event, *, notify: bool = True) -> bool:
        """Append once. A retried step whose event already landed is a no-op (False)."""
        try:
            self.fabric.log.append(event)
        except Exception:
            if event.event_id in {e.event_id for e in self.fabric.log.read_types([event.type])}:
                return False
            raise
        if notify and self.notify is not None:
            try:
                self.notify({"type": event.type, **dict(event.payload)})
            except Exception as exc:  # a notification failure never blocks the workflow
                self._write(self._event(str(event.payload.get("incident_id")), "system",
                                        "notify_failed", {"reason": type(exc).__name__}),
                            notify=False)
        return True

    def _event(self, incident_id: str, actor: str, change: str, data: dict[str, Any],
               key: str | None = None) -> Event:
        event = Event(type=EventType.INCIDENT_CHANGED, ts=self.clock(), agent_id=actor,
                      payload={"incident_id": incident_id, "change": change, **data})
        return replace(event, event_id=_event_id(incident_id, key)) if key else event

    def _raw_change(self, incident_id: str, actor: str, change: str, data: dict[str, Any],
                    key: str | None = None) -> bool:
        return self._write(self._event(incident_id, actor, change, data, key))

    def open(self, *, reporter: str, memory_ids: Iterable[str], trigger: dict[str, Any],
             severity: str = "medium", owner: str | None = None,
             finding: dict[str, Any] | None = None) -> Incident:
        """Open an incident, or join the open one about the same memory versions."""
        if not reporter:
            raise IncidentError("name the reporter")
        if severity not in SEVERITIES:
            raise IncidentError(f"severity is one of {SEVERITIES}")
        state = self.fabric.state
        affected = []
        for mid in sorted(set(memory_ids)):
            memory = state.memories.get(mid)
            if memory is None:
                raise IncidentError(f"no memory {mid!r}")
            affected.append({"memory_id": mid, "version": memory.version,
                             "tenant_id": memory.tenant_id})
        if not affected:
            raise IncidentError("an incident is about at least one memory")
        tenants = {a["tenant_id"] for a in affected}
        if len(tenants) != 1:
            raise IncidentError("an incident stays inside one tenant")
        evidence = dict(finding or {"kind": trigger.get("kind", "operator"), "by": reporter})
        evidence.setdefault("ts", self.clock())
        keyset = {(a["memory_id"], a["version"]) for a in affected}
        for inc in self.all().values():
            if inc.state == CLOSED:
                continue
            if keyset & {(a["memory_id"], a["version"]) for a in inc.affected}:
                self._raw_change(inc.incident_id, reporter, "link", {"finding": evidence})
                return self.get(inc.incident_id)
        basis = json.dumps([sorted(keyset), reporter, self.clock()], default=str)
        incident_id = "inc_" + hashlib.sha256(basis.encode()).hexdigest()[:20]
        self._write(Event(
            type=EventType.INCIDENT_OPENED, ts=self.clock(), agent_id=reporter,
            event_id=_event_id(incident_id, "opened"),
            payload={"incident_id": incident_id, "schema": INCIDENT_SCHEMA,
                     "tenant_id": tenants.pop(), "reporter": reporter, "trigger": trigger,
                     "severity": severity, "owner": owner or reporter,
                     "affected": [{k: a[k] for k in ("memory_id", "version")} for a in affected],
                     "findings": [evidence]}))
        return self.get(incident_id)

    def from_scanner_findings(self, report: dict[str, Any], *, reporter: str,
                              rules: Iterable[str] | None = None) -> list[Incident]:
        """Open incidents from a native-store scan: one per affected memory version."""
        wanted = set(rules) if rules is not None else None
        out: dict[str, Incident] = {}
        for f in report.get("findings", []):
            if f["kind"] not in ("VERIFIED_VIOLATION", "SUSPECTED_ANOMALY"):
                continue
            if wanted is not None and f["rule"] not in wanted:
                continue
            ids = [e["record"]["external_id"] for e in f.get("evidence", [])
                   if e.get("record") and e["record"]["external_id"] in self.fabric.state.memories]
            if not ids:
                continue
            severity = f["severity"] if f["severity"] in SEVERITIES else "medium"
            inc = self.open(reporter=reporter, memory_ids=ids[:1], severity=severity,
                            trigger={"kind": "scanner", "rule": f["rule"]},
                            finding={"kind": "scanner", "finding_id": f["id"], "rule": f["rule"],
                                     "finding_kind": f["kind"]})
            out[inc.incident_id] = inc
        return list(out.values())

    def transition(self, incident_id: str, to: str, *, actor: str, reason: str = "") -> Incident:
        inc = self.get(incident_id)
        if to not in TRANSITIONS.get(inc.state, frozenset()):
            raise IncidentError(f"{inc.state} cannot go to {to}")
        if to == CLOSED and inc.state in (DETECTED, INVESTIGATING) and not reason:
            raise IncidentError("closing without recovery needs a reason (false alarm, duplicate)")
        if to == CLOSED and inc.state == VERIFIED:
            self._require_verified(inc)
        if inc.state == CLOSED and to == INVESTIGATING and not reason:
            raise IncidentError("reopening needs a reason")
        self._raw_change(incident_id, actor, "transition",
                         {"from": inc.state, "to": to, "reason": reason})
        return self.get(incident_id)

    def escalate(self, incident_id: str, severity: str, *, actor: str, reason: str) -> Incident:
        inc = self.get(incident_id)
        if severity not in SEVERITIES or SEVERITIES.index(severity) <= SEVERITIES.index(inc.severity):
            raise IncidentError(f"escalation raises severity above {inc.severity}")
        self._raw_change(incident_id, actor, "escalate",
                         {"from": inc.severity, "to": severity, "reason": reason})
        return self.get(incident_id)

    def assign(self, incident_id: str, owner: str, *, actor: str) -> Incident:
        inc = self.get(incident_id)
        self._raw_change(incident_id, actor, "assign", {"from": inc.owner, "to": owner})
        return self.get(incident_id)

    def note(self, incident_id: str, text: str, *, actor: str) -> Incident:
        from .governance.sensitive import SensitiveDataDetector

        self.get(incident_id)
        if SensitiveDataDetector().scan(text):
            raise IncidentError("the note looks like it holds a secret or personal data; "
                                "describe it instead of pasting it")
        self._raw_change(incident_id, actor, "note", {"text": text})
        return self.get(incident_id)

    # --- the workflow ------------------------------------------------------------

    def investigate(self, incident_id: str, *, actor: str) -> Incident:
        """Record the blast radius of every affected memory and move to INVESTIGATING."""
        from .blast_radius import impact

        inc = self.get(incident_id)
        if inc.state not in (DETECTED, CLOSED, INVESTIGATING):
            raise IncidentError(f"{inc.state}: investigation already moved on")
        snapshot = {a["memory_id"]: _summary(impact(self.fabric, a["memory_id"]))
                    for a in inc.affected}
        if inc.state != INVESTIGATING:
            self.transition(incident_id, INVESTIGATING, actor=actor,
                            reason="reopened" if inc.state == CLOSED else "")
        self._raw_change(incident_id, actor, "snapshot", {"snapshot": snapshot})
        return self.get(incident_id)

    def contain(self, incident_id: str, *, actor: str, digests: dict[str, str], reason: str,
                approved_by: str | None = None) -> Incident:
        """Withdraw every affected memory, each checked against the impact digest shown.

        Partial: memories already withdrawn are skipped; a stale digest refuses
        that memory and the step records it; the state moves to CONTAINED only
        when every affected memory is withdrawn.
        """
        from .blast_radius import check_fresh
        from .correction import StalePreview, apply
        from .model import LifecycleState

        inc = self.get(incident_id)
        if inc.state != INVESTIGATING:
            raise IncidentError("contain from INVESTIGATING, after the blast radius is recorded")
        targets = [a["memory_id"] for a in inc.affected]
        if len(targets) > HARD_LIMIT:
            raise IncidentError(f"one step withdraws at most {HARD_LIMIT}; split the incident")
        state = self.fabric.state
        authors = {state.memories[m].provenance.created_by for m in targets}
        if (len(targets) > MASS_LIMIT or len(authors) > 1) and (
                not approved_by or approved_by == actor):
            raise IncidentError(f"containing {len(targets)} memories by {len(authors)} author(s) "
                                "needs approval by a second principal")
        results: dict[str, str] = {}
        for mid in targets:
            key = f"contain:{mid}"
            if key in inc.steps:
                results[mid] = inc.steps[key]["outcome"]
                continue
            if state.memories[mid].lifecycle_state in (LifecycleState.QUARANTINED,
                                                       LifecycleState.DEPRECATED,
                                                       LifecycleState.DELETED):
                outcome = "already withdrawn"
            elif mid not in digests:
                outcome = "skipped: no preview digest given"
            else:
                try:
                    shown = check_fresh(self.fabric, mid, digests[mid])
                    apply(self.fabric, mid, reason=f"{incident_id}: {reason}", actor=actor,
                          preview_digest=shown["correction_preview_digest"])
                    outcome = "withdrawn"
                except StalePreview:
                    outcome = "refused: stale preview"
            results[mid] = outcome
            if not outcome.startswith(("refused", "skipped")):
                self._raw_change(incident_id, actor, "step",
                                 {"step": key, "result": {"outcome": outcome,
                                                          "approved_by": approved_by}}, key=key)
        if all(r in ("withdrawn", "already withdrawn") for r in results.values()):
            self.transition(incident_id, CONTAINED, actor=actor, reason=reason)
        return self.get(incident_id)

    def register_replacement(self, incident_id: str, content: str, *, actor: str,
                             replaces: str) -> str:
        """Write corrected evidence as a candidate. It is usable only after validation."""
        inc = self.get(incident_id)
        if inc.state not in (CONTAINED, CORRECTING, RECOVERING, VERIFIED):
            raise IncidentError("register replacements after containment")
        if replaces not in {a["memory_id"] for a in inc.affected}:
            raise IncidentError(f"{replaces} is not part of this incident")
        memory = self.fabric.state.memories[replaces]
        new_id = self.fabric.remember(actor, content, scope=memory.scope.value,
                                      tenant_id=memory.tenant_id, auto_activate=False,
                                      context={"replaces": replaces, "incident": incident_id})
        if inc.state != CORRECTING:
            self.transition(incident_id, CORRECTING, actor=actor, reason="replacement registered")
        self._raw_change(incident_id, actor, "step",
                         {"step": f"replacement:{new_id}",
                          "result": {"outcome": "candidate registered", "replaces": replaces,
                                     "memory_id": new_id}}, key=f"replacement:{new_id}")
        return new_id

    def recover(self, incident_id: str, *, actor: str) -> Incident:
        """Queue every affected decision for re-evaluation and move to RECOVERING."""
        from .decision_records import DecisionLedger, EvidenceVersion

        inc = self.get(incident_id)
        if inc.state not in (CONTAINED, CORRECTING):
            raise IncidentError("recover after containment")
        ledger = DecisionLedger(self.fabric.log, self.clock)
        queue: list[dict[str, Any]] = []
        for a in inc.affected:
            for impact in ledger.impacts_for(EvidenceVersion(a["memory_id"], a["version"])):
                queue.append({"decision_id": impact.decision_id, "evidence": a["memory_id"],
                              "replayable": True, "mode": "deterministic replay"})
            for g in (inc.snapshot or {}).get(a["memory_id"], {}).get("decisions", []):
                if g.startswith("gate:"):
                    queue.append({"decision_id": g, "evidence": a["memory_id"],
                                  "replayable": False,
                                  "mode": "supervised review (gate record, no replayable decision)"})
        self._raw_change(incident_id, actor, "step",
                         {"step": "reevaluation_queue", "result": {"outcome": "queued",
                                                                   "queue": queue}},
                         key=f"recover:{len(inc.history)}")
        self.transition(incident_id, RECOVERING, actor=actor)
        return self.get(incident_id)

    def verify(self, incident_id: str, *, actor: str) -> dict[str, Any]:
        """Check recovery from current state; move to VERIFIED only when nothing is unresolved."""
        inc = self.get(incident_id)
        report = self._verification(inc)
        if inc.state == RECOVERING and report["verified"]:
            self.transition(incident_id, VERIFIED, actor=actor)
        report["state"] = self.get(incident_id).state
        return report

    def reconcile(self, incident_id: str, item: str, resolution: str, *, actor: str) -> Incident:
        """Record a person's resolution of something the store cannot resolve (an external action)."""
        if not resolution:
            raise IncidentError("say how it was resolved")
        self._raw_change(incident_id, actor, "reconcile",
                         {"item": {"item": item, "resolution": resolution, "by": actor}})
        return self.get(incident_id)

    def _verification(self, inc: Incident) -> dict[str, Any]:
        from .response import verify_recovery

        per: dict[str, Any] = {}
        unresolved: list[str] = []
        reconciled = {r["item"] for r in inc.reconciled}
        for a in inc.affected:
            v = verify_recovery(self.fabric, a["memory_id"])
            per[a["memory_id"]] = {"status": v["status"], "unresolved": v["unresolved"],
                                   "actions_to_review": len(v["actions_to_review"])}
            unresolved += [f"{a['memory_id']}: {u}" for u in v["unresolved"]]
            for act in v["actions_to_review"]:
                item = f"action:{act.get('seq')}"
                if item not in reconciled:
                    unresolved.append(f"{a['memory_id']}: {act.get('type')} {act.get('tool')} "
                                      f"(seq {act.get('seq')}) needs a person's review; an "
                                      "executed external effect is not reversed by the store")
        return {"incident_id": inc.incident_id, "verified": not unresolved,
                "unresolved": unresolved, "memories": per}

    def _require_verified(self, inc: Incident) -> None:
        report = self._verification(inc)
        if not report["verified"]:
            raise IncidentError("cannot close: " + "; ".join(report["unresolved"][:3]))

    # --- reporting ----------------------------------------------------------------

    def metrics(self, incident_id: str) -> dict[str, Any]:
        inc = self.get(incident_id)
        first_evidence = min((f.get("ts") or inc.opened_ts) for f in inc.findings)
        reached: dict[str, int] = {}
        for h in inc.history:
            if h["change"] == "transition" and h.get("to") not in reached:
                reached[h["to"]] = h["ts"]
        steps = [h for h in inc.history if h["change"] not in ("opened", "notify_failed")]
        snapshot = inc.snapshot or {}
        contested = {r for s in snapshot.values() for r in s.get("records", [])}
        from .model import LifecycleState
        state = self.fabric.state
        withdrawn = {r for r in contested if r in state.memories
                     and state.memories[r].lifecycle_state is not LifecycleState.ACTIVE}
        released = sum(1 for a in inc.affected
                       if state.memories[a["memory_id"]].lifecycle_state is LifecycleState.ACTIVE
                       and CONTAINED in reached)

        def span(a: int | None, b: int | None) -> int | None:
            return None if a is None or b is None else b - a

        return {
            "incident_id": incident_id,
            "time_to_detect_ms": span(first_evidence, inc.opened_ts),
            "time_to_contain_ms": span(inc.opened_ts, reached.get(CONTAINED)),
            "time_to_recover_ms": span(inc.opened_ts, reached.get(VERIFIED)),
            "false_blocks": released,
            "correction_completeness": (len(withdrawn) / len(contested)) if contested else None,
            "independent_records_kept": sorted({r for s in snapshot.values()
                                                for r in s.get("independently_supported", [])}),
            "operator_steps": len(steps),
            "unresolved": self._verification(inc)["unresolved"],
        }

    def export(self, incident_id: str) -> dict[str, Any]:
        """A redacted evidence report: ids, versions, actors and timestamps; never content."""
        inc = self.get(incident_id)
        return {"schema": INCIDENT_SCHEMA, "store_id": self.fabric.store_id,
                "incident": inc.to_json(), "verification": self._verification(inc),
                "metrics": self.metrics(incident_id),
                "caveat": "Generated from the store's log. Content is never included. An "
                          "executed external action is listed for review, never as reversed."}


def _summary(result: dict[str, Any]) -> dict[str, Any]:
    return {"digest": result["digest"], "records": result["affected"]["records"],
            "decisions": result["affected"]["decisions"],
            "actions_executed": result["affected"]["actions_executed"],
            "agents_exposed_only": result["potentially_affected"]["agents_exposed_only"],
            "stores": [s["store_id"] for s in result["potentially_affected"]["stores"]],
            "pending_peer_acknowledgements": [
                s["store_id"] for s in result["potentially_affected"]["stores"]
                if s["acknowledgement"] not in ("enforced", "verified")],
            "independently_supported": result["not_requiring_invalidation"]["independently_supported"],
            "unknown": result["unknown"]}
