"""`memorygovfabric policy ...`: policy as code from the command line (checklist §7).

    memorygovfabric policy template team --tool issue_refund --grant bot:issue_refund > p.json
    memorygovfabric policy validate p.json                       # exit 0 valid, 2 refused
    memorygovfabric policy diff p.json --registry pol.db --against store.db
    memorygovfabric policy propose p.json --registry pol.db --actor ana
    memorygovfabric policy approve team-preset 1 --registry pol.db --actor lead
    memorygovfabric policy show --registry pol.db [--tenant acme]
    memorygovfabric policy explain --registry pol.db --tool issue_refund
    memorygovfabric policy history --registry pol.db
    memorygovfabric policy rollback team-preset 1 --registry pol.db --actor ana

The registry's signing key is read from the file named by `--key-file` or
``MEMORY_FABRIC_POLICY_KEY_FILE``; approvers come from `--approvers` or
``MEMORY_FABRIC_POLICY_APPROVERS`` (comma-separated). Both are the host's
configuration and are never read from a bundle. Every refusal prints
``{"code", "path", "message"}`` and exits 2.
"""

from __future__ import annotations

__stability__ = "experimental"

import json
import os
import sys
from pathlib import Path
from typing import Any

EXIT_OK, EXIT_REFUSED = 0, 2


def add_parsers(add: Any) -> None:
    p = add("policy", cmd_policy,
            "Memory policy as code: validate, diff, propose, approve, roll back and explain "
            "versioned policy bundles (WRITES the registry for propose/approve/reject/rollback)")
    p.add_argument("action", choices=["validate", "template", "diff", "propose", "approve",
                                      "reject", "rollback", "show", "explain", "history"],
                   help="what to do")
    p.add_argument("target", nargs="?",
                   help="a bundle file (validate/diff/propose), a mode (template) or a "
                        "bundle name (approve/reject/rollback/history)")
    p.add_argument("revision", nargs="?", type=int,
                   help="the revision to approve, reject or roll back to")
    p.add_argument("--registry", help="the policy registry file (SQLite)")
    p.add_argument("--key-file", help="file holding the registry's signing key "
                   "(default: $MEMORY_FABRIC_POLICY_KEY_FILE)")
    p.add_argument("--approvers", help="comma-separated people allowed to activate a "
                   "revision (default: $MEMORY_FABRIC_POLICY_APPROVERS)")
    p.add_argument("--actor", help="who proposes, approves or rejects; recorded")
    p.add_argument("--note", default="", help="why; recorded with a proposal or rejection")
    p.add_argument("--tenant", help="the tenant whose merged policy to show, explain or diff")
    p.add_argument("--tool", action="append", default=[],
                   help="template: a protected tool to include; explain: one tool")
    p.add_argument("--grant", action="append", default=[], metavar="AGENT:TOOL",
                   help="template: grant AGENT the TOOL")
    p.add_argument("--against", metavar="STORE",
                   help="diff: also replay this store's recorded gate decisions and list "
                        "the pending grants the change would void (read-only)")
    p.add_argument("--acknowledge-loosening", action="store_true",
                   help="approve: accept a revision that loosens the merged policy")


def _out(obj: Any) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True, default=str))


def _refuse(exc: Any) -> int:
    _out({"refused": exc.to_json()})
    return EXIT_REFUSED


def _read(path: str | None) -> str:
    if not path:
        raise SystemExit("a bundle file is required")
    return Path(path).read_text(encoding="utf-8")


def _registry(args: Any) -> Any:
    from .policy_code import PolicyRegistry

    if not args.registry:
        raise SystemExit("--registry is required for this action")
    key_file = args.key_file or os.environ.get("MEMORY_FABRIC_POLICY_KEY_FILE")
    if not key_file:
        raise SystemExit("a signing key is required: --key-file or "
                         "MEMORY_FABRIC_POLICY_KEY_FILE")
    key = Path(key_file).read_bytes().strip()
    approvers = args.approvers or os.environ.get("MEMORY_FABRIC_POLICY_APPROVERS", "")
    return PolicyRegistry(args.registry, signing_key=key,
                          approvers=[a.strip() for a in approvers.split(",") if a.strip()])


def cmd_policy(fabric: Any, args: Any) -> int:
    from . import policy_code as pc

    try:
        if args.action == "validate":
            bundle = pc.parse(_read(args.target))
            _out({"valid": True, "name": bundle.name, "digest": bundle.digest,
                  "scope": list(bundle.tenants) if bundle.tenants else "global",
                  "tools": sorted(bundle.tools)})
            return EXIT_OK
        if args.action == "template":
            grants: dict[str, list[str]] = {}
            for item in args.grant:
                agent, _, tool = item.partition(":")
                if not agent or not tool:
                    raise SystemExit(f"--grant takes AGENT:TOOL, not {item!r}")
                grants.setdefault(agent, []).append(tool)
            _out(pc.template(args.target or "team", tools=args.tool or ("issue_refund",),
                             agents=grants))
            return EXIT_OK
        with _registry(args) as reg:
            if args.action == "diff":
                store = None
                if args.against:
                    from .fabric import MemoryFabric

                    if not os.path.exists(args.against):
                        raise SystemExit(f"no store at {args.against}")
                    store = MemoryFabric(args.against)
                try:
                    _out(reg.dry_run(_read(args.target), args.tenant, store))
                finally:
                    if store is not None:
                        store.close()
                return EXIT_OK
            if args.action == "propose":
                rev = reg.propose(_read(args.target), proposer=_actor(args), note=args.note)
                _out(rev.to_json())
                return EXIT_OK
            if args.action in ("approve", "reject", "rollback"):
                if not args.target or args.revision is None:
                    raise SystemExit(f"{args.action} takes NAME REVISION")
                if args.action == "approve":
                    rev = reg.approve(args.target, args.revision, _actor(args),
                                      acknowledge_loosening=args.acknowledge_loosening)
                elif args.action == "reject":
                    rev = reg.reject(args.target, args.revision, _actor(args), args.note)
                else:
                    rev = reg.rollback(args.target, args.revision, proposer=_actor(args))
                _out(rev.to_json())
                return EXIT_OK
            if args.action == "history":
                _out([r.to_json() for r in reg.history(args.target)])
                return EXIT_OK
            effective = reg.effective(args.tenant)
            if args.action == "show":
                _out(effective.to_json())
            else:
                _out(pc.explain(effective, args.tool[0] if args.tool else None))
            return EXIT_OK
    except pc.PolicyError as exc:
        return _refuse(exc)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"cannot read: {exc}", file=sys.stderr)
        return EXIT_REFUSED


def _actor(args: Any) -> str:
    if not args.actor:
        raise SystemExit("--actor is required: every registry change records who made it")
    return str(args.actor)
