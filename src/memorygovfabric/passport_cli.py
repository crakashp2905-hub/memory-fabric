"""`memorygovfabric passport`: issue, verify, import and revoke trust passports.

Exit codes: 0 valid (or done), 2 refused or invalid, 3 valid only offline
(no current revocation list was supplied, so freshness is unknown).
"""

from __future__ import annotations

__stability__ = "experimental"

import base64
import json
import os
from pathlib import Path
from typing import Any

EXIT_OK, EXIT_REFUSED, EXIT_OFFLINE = 0, 2, 3


def add_parsers(add: Any) -> None:
    p = add("passport", cmd_passport,
            "Trust passports: signed, portable statements about one memory, verified with the "
            "issuer's public key; imports arrive quarantined")
    p.add_argument("action", choices=["keygen", "issue", "verify", "import", "revoke",
                                      "trust-add", "trust-revoke"], help="what to do")
    p.add_argument("target", nargs="?",
                   help="issue: memory id; verify/import: passport file; "
                        "revoke: comma-separated passport ids")
    p.add_argument("--key", help="issuer key file written by `passport keygen`")
    p.add_argument("--issuer", help="keygen/trust-add/trust-revoke: issuer id")
    p.add_argument("--key-id", default="k1", help="keygen/trust-add/trust-revoke: key id")
    p.add_argument("--public-key", help="trust-add: base64 Ed25519 public key")
    p.add_argument("--tenants", default="",
                   help="trust-add: comma-separated tenants the issuer may speak for")
    p.add_argument("--scopes", default="team,federated",
                   help="trust-add: comma-separated scopes accepted from the issuer")
    p.add_argument("--not-before-ms", type=int, default=0, help="trust-add: key window start")
    p.add_argument("--not-after-ms", type=int, help="trust-add: key window end")
    p.add_argument("--trust", help="trust store JSON file (verify/import/trust-*)")
    p.add_argument("--audience", help="issue: recipient store id; verify: this store's id "
                                      "(default: the open store's id)")
    p.add_argument("--ttl-hours", type=float, default=24.0, help="issue: lifetime in hours")
    p.add_argument("--include-content", action="store_true",
                   help="issue: include the memory's content (needs --permission)")
    p.add_argument("--permission", help="issue: the permission under which content may leave")
    p.add_argument("--policy-digest", help="issue: digest of the policy in force")
    p.add_argument("--revocations", action="append", default=[],
                   help="verify/import: a revocation list file (repeatable)")
    p.add_argument("--revoke-key", action="append", default=[],
                   help="revoke: also declare this key id of the issuer revoked")
    p.add_argument("--sequence", type=int, help="revoke: list sequence number (increasing)")
    p.add_argument("--replay-db", help="import: replay guard file "
                                       "(default $MEMORY_FABRIC_PASSPORT_REPLAY or <db>.passports)")
    p.add_argument("--agent", default="passport-import", help="import: recipient agent id")
    p.add_argument("--require-fresh", action="store_true",
                   help="import: refuse unless a current revocation list verified")
    p.add_argument("--out", help="write the passport / list / key here instead of stdout")


def _emit(obj: Any, out: str | None = None) -> None:
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False)
    if out:
        Path(out).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def _load(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _issuer(args: Any) -> Any:
    from . import passport as pp

    if not args.key:
        raise pp.PassportRefused("NO_KEY", "--key is required")
    key = _load(args.key)
    return pp.Issuer(key["issuer_id"], key["key_id"], bytes.fromhex(key["private_key_hex"]))


def _refused(err: Any) -> int:
    print(json.dumps({"refused": err.to_json()}, sort_keys=True))
    return EXIT_REFUSED


def cmd_passport(fabric: Any, args: Any) -> int:
    from . import passport as pp

    try:
        return _run(fabric, args, pp)
    except pp.PassportRefused as err:
        return _refused(err)
    except (OSError, KeyError, ValueError) as err:
        return _refused(pp.PassportRefused("INVALID", str(err)))


def _run(fabric: Any, args: Any, pp: Any) -> int:
    action = args.action
    if action == "keygen":
        if not args.issuer or not args.out:
            raise pp.PassportRefused("INVALID", "keygen needs --issuer and --out")
        private, public = pp.generate_key()
        fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"issuer_id": args.issuer, "key_id": args.key_id,
                       "private_key_hex": private.hex()}, fh)
        _emit({"issuer_id": args.issuer, "key_id": args.key_id,
               "public_key": base64.b64encode(public).decode("ascii"),
               "key_file": args.out})
        return EXIT_OK
    if action in ("trust-add", "trust-revoke"):
        if not args.trust or not args.issuer:
            raise pp.PassportRefused("INVALID", f"{action} needs --trust and --issuer")
        trust = pp.TrustStore.load(args.trust)
        if action == "trust-add":
            if not args.public_key:
                raise pp.PassportRefused("INVALID", "trust-add needs --public-key")
            trust.add(pp.TrustedKey(
                args.issuer, args.key_id, base64.b64decode(args.public_key, validate=True),
                not_before_ms=args.not_before_ms, not_after_ms=args.not_after_ms,
                tenants=frozenset(t for t in args.tenants.split(",") if t),
                scopes=frozenset(s for s in args.scopes.split(",") if s)))
        else:
            trust.revoke(args.issuer, args.key_id, pp._now_ms())
        trust.save(args.trust)
        _emit(trust.to_json())
        return EXIT_OK
    if action == "issue":
        if not args.target or not args.audience:
            raise pp.PassportRefused("INVALID", "issue needs a memory id and --audience")
        doc = _issuer(args).issue(fabric, args.target, audience=args.audience,
                                  ttl_ms=int(args.ttl_hours * 3600 * 1000),
                                  include_content=args.include_content,
                                  content_permission=args.permission,
                                  policy_digest=args.policy_digest)
        _emit(doc, args.out)
        return EXIT_OK
    if action == "revoke":
        if args.sequence is None:
            raise pp.PassportRefused("INVALID", "revoke needs --sequence")
        ids = [i for i in (args.target or "").split(",") if i]
        _emit(_issuer(args).revocations(ids, sequence=args.sequence,
                                        revoked_keys=args.revoke_key), args.out)
        return EXIT_OK
    if not args.target or not args.trust:
        raise pp.PassportRefused("INVALID", f"{action} needs a passport file and --trust")
    doc = _load(args.target)
    trust = pp.TrustStore.load(args.trust)
    lists = [_load(p) for p in args.revocations]
    if action == "verify":
        result = pp.verify(doc, trust, audience=args.audience or fabric.store_id,
                           revocations=lists)
        _emit(result.to_json())
        if not result.valid:
            return EXIT_REFUSED
        return EXIT_OK if result.status == pp.VALID else EXIT_OFFLINE
    replay_path = (args.replay_db or os.environ.get("MEMORY_FABRIC_PASSPORT_REPLAY")
                   or f"{getattr(args, 'db', None) or 'memory.db'}.passports")
    guard = pp.ReplayGuard(replay_path)
    try:
        out = pp.import_passport(fabric, doc, trust, recipient_agent=args.agent, replay=guard,
                                 revocations=lists, require_fresh=args.require_fresh)
    finally:
        guard.close()
    _emit(out)
    return EXIT_OK
