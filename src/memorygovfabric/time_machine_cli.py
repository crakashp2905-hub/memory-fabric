"""`memorygovfabric timemachine`: reconstruct and compare recorded decisions (read-only)."""

from __future__ import annotations

__stability__ = "experimental"

import json
from typing import Any

from .identity import DEFAULT_TENANT

EXIT_OK, EXIT_NON_REPLAYABLE, EXIT_MISSING = 0, 3, 4


def add_parsers(add: Any) -> None:
    p = add("timemachine", cmd_timemachine,
            "Reconstruct a recorded decision: evidence available, exposed and omitted, policy, "
            "authorization, outcome; compare with now (read-only)")
    p.add_argument("action", choices=["list", "show", "compare", "counterfactual", "export",
                                      "timeline"], help="what to do")
    p.add_argument("ref", nargs="?",
                   help="a context receipt id (ctx_...) or action:<seq>; for timeline, "
                        "an optional memory id")
    p.add_argument("--tenant", default=DEFAULT_TENANT,
                   help=f"tenant the decision belongs to (default {DEFAULT_TENANT})")
    p.add_argument("--agent", help="list: only this agent's decisions")
    p.add_argument("--viewer", default="auditor",
                   help="export: principal the export is prepared for")
    p.add_argument("--include-content", action="store_true",
                   help="export: include content the viewer may read now (never erased content)")
    p.add_argument("--policy-id", help="compare: the policy id in force now")
    p.add_argument("--json", dest="tm_json", action="store_true", help="emit JSON")


def _emit(obj: Any) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True, default=str))


def cmd_timemachine(fabric: Any, args: Any) -> int:
    from . import time_machine as tm

    as_json = bool(getattr(args, "tm_json", False) or getattr(args, "json", False))
    tenant = args.tenant
    if args.action == "list":
        points = [p.to_json() for p in tm.decisions(fabric, tenant, agent_id=args.agent)]
        if as_json:
            _emit(points)
        else:
            for p in points:
                print(f"{p['seq']:>8}  {p['kind']:<7}  {p['agent_id']:<16}  {p['ref']}")
            if not points:
                print("no recorded decisions in this tenant")
        return EXIT_OK
    if args.action == "timeline":
        _emit(tm.timeline(fabric, tenant, memory_id=args.ref))
        return EXIT_OK
    if not args.ref:
        print("refused: a decision reference is required (see `timemachine list`)")
        return 2
    try:
        if args.action == "show":
            out = tm.reconstruct(fabric, args.ref, tenant_id=tenant)
        elif args.action == "compare":
            out = tm.compare(fabric, args.ref, tenant_id=tenant, current_policy_id=args.policy_id)
        elif args.action == "counterfactual":
            out = tm.counterfactual(fabric, args.ref, tenant_id=tenant)
        else:
            out = tm.export(fabric, args.ref, tenant_id=tenant, viewer=args.viewer,
                            include_content=args.include_content)
    except tm.DecisionNotFound:
        print(f"no decision {args.ref} in tenant {tenant}")
        return EXIT_MISSING
    if as_json or args.action == "export":
        _emit(out)
    else:
        _summary(out)
    replay = out.get("replay")
    status = replay.get("status") if isinstance(replay, dict) else replay
    return EXIT_NON_REPLAYABLE if status == tm.NON_REPLAYABLE else EXIT_OK


def _summary(out: dict[str, Any]) -> None:
    d = out["decision"]
    print(f"{d['kind']} decision {d['ref']}  seq {d['seq']}  agent {d['agent_id']}")
    if "label" in out:
        print(f"  {out['label']}")
        print(f"  would withhold now: {', '.join(out['would_withhold']) or 'nothing'}")
        return
    if "evidence" in out:
        for row in out["evidence"]:
            print(f"  {row['memory_id']} v{row['version_then']}: "
                  f"{'; '.join(row['changed']) or 'unchanged'}")
        print(f"  policy changed: {out['policy']['changed']}")
        return
    print(f"  replay: {out['replay']['status']}  input digest {out['replay']['input_digest'][:16]}")
    for e in out["exposed"]:
        print(f"  exposed {e['memory_id']} v{e['version']} ({e['lifecycle_then']}) {e['replay']}")
    for o in out["omitted"]:
        print(f"  omitted {o.get('id') or o.get('missing_evidence_set') or o.get('claim_id')}: "
              f"{o.get('reason')}")
    if out["authorization"]:
        a = out["authorization"]
        print(f"  authorization: {'allowed' if a['allowed'] else 'refused'} "
              f"{', '.join(a['reason_codes'])}")
    print(f"  not reconstructable: {', '.join(out['unknown'])}")
