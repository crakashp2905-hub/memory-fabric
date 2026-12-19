"""`memorygovfabric blast-radius` and `memorygovfabric incidents ...` (checklist §4, §5).

    memorygovfabric --db store.db blast-radius MEMORY_ID
    memorygovfabric --db store.db incidents open MEMORY_ID --reporter ana --severity high
    memorygovfabric --db store.db incidents investigate INC --actor ana
    memorygovfabric --db store.db incidents contain INC --actor ana --reason "..." [--approved-by lead]
    memorygovfabric --db store.db incidents recover INC --actor ana
    memorygovfabric --db store.db incidents verify INC --actor ana     # exit 0 verified, 3 unresolved
    memorygovfabric --db store.db incidents close INC --actor ana

`contain` uses the digest recorded at `investigate`, so a blast radius that
changed in between is refused, per memory, and nothing is withdrawn for it.
"""

from __future__ import annotations

__stability__ = "beta"

import json
from typing import Any

EXIT_OK, EXIT_UNRESOLVED, EXIT_REFUSED, EXIT_MISSING = 0, 3, 2, 4


def add_parsers(add: Any) -> None:
    p = add("blast-radius", cmd_blast_radius,
            "What withdrawing a memory would touch: affected, potentially affected, unknown "
            "(read-only)")
    p.add_argument("id", help="the memory to assess")
    p.add_argument("--max-nodes", type=int, default=5000, help="traversal node budget")
    p.add_argument("--max-depth", type=int, default=32, help="traversal depth budget")
    p.add_argument("--gateway-db", help="join copies this gateway delivered to an external "
                   "provider (opened read-only)")

    p = add("incidents", cmd_incidents,
            "Incident lifecycle: open, investigate, contain, correct, recover, verify, close "
            "(WRITES except list/show/export)")
    p.add_argument("action", choices=["list", "open", "show", "investigate", "contain", "replace",
                                      "recover", "verify", "reconcile", "note", "escalate",
                                      "close", "reopen", "export"],
                   help="what to do")
    p.add_argument("target", nargs="?",
                   help="incident id; for open, the memory id the incident is about")
    p.add_argument("--actor", help="who is doing this; recorded with every change")
    p.add_argument("--reporter", help="who reported it (open)")
    p.add_argument("--severity", default="medium", help="low, medium, high or critical")
    p.add_argument("--reason", default="", help="why; recorded with the change")
    p.add_argument("--approved-by", help="second principal approving a mass containment")
    p.add_argument("--content", help="corrected text for replace; registered as a candidate")
    p.add_argument("--replaces", help="the affected memory a replacement corrects")
    p.add_argument("--item", help="what reconcile resolves, e.g. action:42")
    p.add_argument("--text", help="note text (refused if it looks like a secret)")


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_blast_radius(fabric: Any, args: Any) -> int:
    from .blast_radius import TraversalRefused, impact

    if args.id not in fabric.state.memories:
        print(f"no memory {args.id}")
        return EXIT_MISSING
    try:
        result = impact(fabric, args.id, max_nodes=args.max_nodes, max_depth=args.max_depth,
                        gateway_db=args.gateway_db)
    except FileNotFoundError as exc:
        print(f"refused: {exc}")
        return EXIT_REFUSED
    except TraversalRefused as exc:
        print(f"refused: {exc}")
        return EXIT_REFUSED
    if getattr(args, "json", False):
        _print(result)
        return EXIT_OK
    a, p = result["affected"], result["potentially_affected"]
    print(f"Blast radius of {args.id}  (snapshot seq {result['snapshot_seq']}, "
          f"digest {result['digest'][:16]})")
    print(f"  affected: {len(a['records'])} record(s), {len(a['decisions'])} decision(s), "
          f"{len(a['actions_executed'])} executed action(s), "
          f"{len(a['agents_relied'])} agent(s) that cited it")
    print(f"  potentially affected: {len(p['agents_exposed_only'])} agent(s) exposed only, "
          f"{len(p['stores'])} store(s), {len(p['actions_pending_reconciliation'])} "
          "action(s) pending reconciliation"
          + (f", {len(p['provider_copies'])} provider cop(ies)" if "provider_copies" in p
             else ""))
    kept = result["not_requiring_invalidation"]["independently_supported"]
    print(f"  kept on independent support: {len(kept)}")
    for u in result["unknown"]:
        print(f"  unknown: {u}")
    if result["traversal"]["truncated"]:
        print(f"  traversal truncated: {result['traversal']['truncated']}")
    return EXIT_OK


def cmd_incidents(fabric: Any, args: Any) -> int:
    from .correction import StalePreview
    from .incidents import CLOSED, INVESTIGATING, IncidentError, IncidentLedger

    ledger = IncidentLedger(fabric)
    action = args.action
    try:
        if action == "list":
            rows = [{"incident_id": i.incident_id, "state": i.state, "severity": i.severity,
                     "owner": i.owner, "affected": [a["memory_id"] for a in i.affected]}
                    for i in ledger.all().values()]
            _print(rows)
            return EXIT_OK
        if not args.target:
            print(f"incidents {action} needs a target")
            return EXIT_REFUSED
        if action == "open":
            inc = ledger.open(reporter=args.reporter or args.actor or "", memory_ids=[args.target],
                              trigger={"kind": "operator"}, severity=args.severity)
            _print({"incident_id": inc.incident_id, "state": inc.state})
            return EXIT_OK
        if action in ("show", "export"):
            _print(ledger.export(args.target) if action == "export"
                   else ledger.get(args.target).to_json())
            return EXIT_OK
        if not args.actor:
            print(f"incidents {action} needs --actor: every change is attributed")
            return EXIT_REFUSED
        actor = args.actor
        if action == "investigate":
            inc = ledger.investigate(args.target, actor=actor)
            _print({"state": inc.state, "snapshot": inc.snapshot})
        elif action == "contain":
            inc = ledger.get(args.target)
            digests = {m: s["digest"] for m, s in (inc.snapshot or {}).items()}
            inc = ledger.contain(args.target, actor=actor, reason=args.reason, digests=digests,
                                 approved_by=args.approved_by)
            _print({"state": inc.state,
                    "steps": {k: v for k, v in inc.steps.items() if k.startswith("contain:")}})
            if inc.state == INVESTIGATING:
                print("not contained: a blast radius changed since it was recorded; "
                      "investigate again to record the current one")
                return EXIT_UNRESOLVED
        elif action == "replace":
            new_id = ledger.register_replacement(args.target, args.content or "", actor=actor,
                                                 replaces=args.replaces or "")
            _print({"candidate": new_id, "note": "validate it before it can be used"})
        elif action == "recover":
            _print({"state": ledger.recover(args.target, actor=actor).state})
        elif action == "verify":
            report = ledger.verify(args.target, actor=actor)
            _print(report)
            return EXIT_OK if report["verified"] else EXIT_UNRESOLVED
        elif action == "reconcile":
            ledger.reconcile(args.target, args.item or "", args.reason, actor=actor)
        elif action == "note":
            ledger.note(args.target, args.text or "", actor=actor)
        elif action == "escalate":
            ledger.escalate(args.target, args.severity, actor=actor, reason=args.reason)
        elif action == "close":
            ledger.transition(args.target, CLOSED, actor=actor, reason=args.reason)
        elif action == "reopen":
            ledger.transition(args.target, INVESTIGATING, actor=actor, reason=args.reason)
        return EXIT_OK
    except KeyError as exc:
        print(f"not found: {exc}")
        return EXIT_MISSING
    except (IncidentError, StalePreview) as exc:
        print(f"refused: {exc}")
        return EXIT_REFUSED
