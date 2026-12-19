"""Memory trust passports: a signed, portable statement about one memory.

A passport (`mf-trust-passport/1`) lets one MemoryGovFabric instance tell
another, across an organisational boundary, *where a memory came from and
what state its issuer recorded for it*, in a form the recipient can check
with nothing but the issuer's public key.

What it carries (the **subject**): the memory id and version, a SHA-256 of
its content, the tenant and scope, the issuer store's log position at issue
time, the derivation references (parents, each with its own content digest,
or marked erased), the federation root when the memory was itself imported,
the valid time, the issuer's correction status for it (lifecycle state,
whether a newer version exists, whether it was erased), an optional policy
digest, and references to the recorded decisions that used it.

What it does **not** carry by default: the content, or the agent ids that
wrote it (only a digest). Content travels only when the issuer passes
`include_content=True` **and** names the permission under which it may leave
(`content_permission`), which the envelope records. Restricted-class memories
never carry content.

What a valid passport proves, stated. That the named issuer, holding a key the
recipient chose to trust for that tenant and scope, signed this statement for
this recipient, that it has not been altered, has not expired, and (when a
revocation list was supplied) had not been revoked as of that list. It does
**not** prove the claim is true, and it confers no authority: an imported
memory arrives **quarantined** and stays there until the recipient's own
review activates it.

Two kinds of signature, kept apart. Local receipts in this package
(`receipts.py`, context receipts) are HMACs under a key the store holds; only
the key holder can check them, so they never cross a boundary. A passport is
signed with Ed25519 from the reviewed `cryptography` package, so any party
holding the public key can verify it. A passport claiming an HMAC algorithm is
refused.

Canonical form. The signature covers the UTF-8 JSON of the envelope without
its `signature` field, with keys sorted, no insignificant whitespace, no
floating-point numbers (times are integer milliseconds) and no NaN. The
schema and test vectors are in docs/passport/.

Signing and verifying need the optional `cryptography` package
(`pip install memorygovfabric[crypto]`); without it `PassportUnavailable` is
raised rather than producing or accepting an unsigned passport.
"""

from __future__ import annotations

__stability__ = "experimental"

import base64
import hashlib
import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Sequence

if TYPE_CHECKING:  # pragma: no cover
    from .fabric import MemoryFabric

FORMAT = "mf-trust-passport/1"
REVOCATION_FORMAT = "mf-passport-revocations/1"
TRUST_FORMAT = "mf-passport-trust/1"
ALGORITHM = "ed25519"
MAX_BYTES = 256 * 1024
MAX_TTL_MS = 30 * 24 * 3600 * 1000
CLOCK_SKEW_MS = 5 * 60 * 1000
DEFAULT_REVOCATION_MAX_AGE_MS = 3600 * 1000
MAX_RECEIPT_REFS = 50

VALID = "valid"
VALID_OFFLINE = "valid_offline"
INVALID = "invalid"

NOTE = ("A valid signature proves who issued this statement and that it is unaltered. It "
        "does not prove the memory is true and grants it no authority here.")


class PassportUnavailable(RuntimeError):
    """Signing or verifying needs the `cryptography` package."""


class PassportRefused(ValueError):
    """An issue or import was refused; `code` is machine-readable."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message

    def to_json(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def _crypto() -> Any:
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except Exception as exc:  # noqa: BLE001 - missing or broken install
        raise PassportUnavailable("passports need the 'cryptography' package "
                                  "(pip install memorygovfabric[crypto])") from exc
    return ed25519


def _no_floats(value: Any, path: str = "$") -> None:
    if isinstance(value, float):
        raise PassportRefused("MALFORMED", f"{path}: floating-point numbers are not canonical")
    if isinstance(value, Mapping):
        for k, v in value.items():
            if not isinstance(k, str):
                raise PassportRefused("MALFORMED", f"{path}: keys must be strings")
            _no_floats(v, f"{path}.{k}")
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _no_floats(v, f"{path}[{i}]")


def canonical(doc: Mapping[str, Any]) -> bytes:
    """The signed bytes: the envelope without `signature`, canonical JSON."""
    body = {k: v for k, v in doc.items() if k != "signature"}
    _no_floats(body)
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _sha256(data: str | bytes) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: Any) -> bytes:
    if not isinstance(text, str):
        raise ValueError("not base64 text")
    return base64.b64decode(text.encode("ascii"), validate=True)


def _now_ms() -> int:
    return int(time.time() * 1000)


def generate_key() -> tuple[bytes, bytes]:
    """(private key, public key) as raw 32-byte Ed25519 keys."""
    from cryptography.hazmat.primitives import serialization

    key = _crypto().Ed25519PrivateKey.generate()
    raw = serialization.Encoding.Raw
    private = key.private_bytes(raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
    return private, key.public_key().public_bytes(raw, serialization.PublicFormat.Raw)


def public_key_of(private_key: bytes) -> bytes:
    from cryptography.hazmat.primitives import serialization

    key = _crypto().Ed25519PrivateKey.from_private_bytes(private_key)
    return key.public_key().public_bytes(serialization.Encoding.Raw,
                                         serialization.PublicFormat.Raw)


# --------------------------------------------------------------------------- trust roots


@dataclass(frozen=True)
class TrustedKey:
    """One issuer key the recipient chose to trust, and for what."""

    issuer_id: str
    key_id: str
    public_key: bytes
    not_before_ms: int = 0
    not_after_ms: int | None = None
    revoked_at_ms: int | None = None
    tenants: frozenset[str] = frozenset()
    """Tenants this issuer may speak for. Empty means none: trust is explicit."""
    scopes: frozenset[str] = frozenset({"team", "federated"})

    def to_json(self) -> dict[str, Any]:
        return {"issuer_id": self.issuer_id, "key_id": self.key_id,
                "public_key": _b64(self.public_key), "not_before_ms": self.not_before_ms,
                "not_after_ms": self.not_after_ms, "revoked_at_ms": self.revoked_at_ms,
                "tenants": sorted(self.tenants), "scopes": sorted(self.scopes)}

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "TrustedKey":
        return cls(issuer_id=str(d["issuer_id"]), key_id=str(d["key_id"]),
                   public_key=_unb64(d["public_key"]),
                   not_before_ms=int(d.get("not_before_ms") or 0),
                   not_after_ms=(None if d.get("not_after_ms") is None
                                 else int(d["not_after_ms"])),
                   revoked_at_ms=(None if d.get("revoked_at_ms") is None
                                  else int(d["revoked_at_ms"])),
                   tenants=frozenset(str(t) for t in d.get("tenants") or ()),
                   scopes=frozenset(str(s) for s in d.get("scopes") or ()))


@dataclass
class TrustStore:
    """The recipient's trust roots: which issuer keys it accepts, for which tenants.

    Rotation is several keys per issuer, each with its own window; a passport
    must be issued inside its key's window. Revoking a key invalidates every
    passport it signed, including earlier ones, because a compromised key can
    backdate.
    """

    keys: list[TrustedKey] = field(default_factory=list)

    def add(self, key: TrustedKey) -> None:
        if self.find(key.issuer_id, key.key_id) is not None:
            raise ValueError(f"{key.issuer_id}/{key.key_id} is already trusted")
        if len(key.public_key) != 32:
            raise ValueError("an Ed25519 public key is 32 bytes")
        self.keys.append(key)

    def find(self, issuer_id: str, key_id: str) -> TrustedKey | None:
        for k in self.keys:
            if k.issuer_id == issuer_id and k.key_id == key_id:
                return k
        return None

    def issuer_keys(self, issuer_id: str) -> list[TrustedKey]:
        return [k for k in self.keys if k.issuer_id == issuer_id]

    def revoke(self, issuer_id: str, key_id: str, at_ms: int) -> None:
        key = self.find(issuer_id, key_id)
        if key is None:
            raise KeyError(f"{issuer_id}/{key_id} is not trusted")
        self.keys[self.keys.index(key)] = TrustedKey(
            key.issuer_id, key.key_id, key.public_key, key.not_before_ms, key.not_after_ms,
            at_ms, key.tenants, key.scopes)

    def to_json(self) -> dict[str, Any]:
        return {"format": TRUST_FORMAT, "keys": [k.to_json() for k in self.keys]}

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "TrustStore":
        if d.get("format") != TRUST_FORMAT:
            raise ValueError(f"not a trust store: format {d.get('format')!r}")
        return cls([TrustedKey.from_json(k) for k in d.get("keys") or ()])

    @classmethod
    def load(cls, path: str | Path) -> "TrustStore":
        p = Path(path)
        if not p.exists():
            return cls()
        return cls.from_json(json.loads(p.read_text(encoding="utf-8")))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_json(), indent=2, sort_keys=True) + "\n",
                              encoding="utf-8")


# --------------------------------------------------------------------------- issuing


def _receipt_refs(fabric: "MemoryFabric", memory_id: str, tenant_id: str) -> list[str]:
    from . import time_machine as tm

    refs: list[str] = []
    for point in tm.decisions(fabric, tenant_id):
        try:
            event = tm._find(fabric, point.ref, tenant_id)
        except tm.DecisionNotFound:  # pragma: no cover - listed then gone
            continue
        if any(e.get("memory_id") == memory_id for e in tm._exposed(event)):
            refs.append(point.ref)
            if len(refs) >= MAX_RECEIPT_REFS:
                break
    return refs


def _version_digest(fabric: "MemoryFabric", memory_id: str, version: int) -> str | None:
    for m in fabric.history(memory_id):
        if m.version == version:
            return _sha256(m.content)
    return None


def _subject(fabric: "MemoryFabric", memory_id: str, policy_digest: str | None,
             ) -> tuple[dict[str, Any], Any]:
    from .federation import ORIGIN_KEY
    from .model import SecurityClass

    state = fabric.state
    if memory_id in state.erased:
        raise PassportRefused("ERASED", "erased content is never passported")
    if memory_id not in state.memories:
        raise PassportRefused("UNKNOWN_MEMORY", f"no memory {memory_id}")
    memory = fabric.get(memory_id)
    derivation: list[dict[str, Any]] = []
    for parent_id, parent_version in memory.provenance.parents:
        ref: dict[str, Any] = {"memory_id": parent_id, "version": int(parent_version)}
        if parent_id in state.erased:
            ref["status"] = "erased"  # the reference survives; its content never travels
        else:
            digest = (_version_digest(fabric, parent_id, int(parent_version))
                      if parent_id in state.memories else None)
            ref["content_sha256"] = digest
            ref["status"] = "present" if digest else "unknown"
        derivation.append(ref)
    origin = memory.context.get(ORIGIN_KEY) if isinstance(memory.context, Mapping) else None
    root = (origin.get("root") if isinstance(origin, Mapping) else None) or None
    seq, chain_digest = fabric.log.chain.head()
    lifecycle = fabric.lifecycle_of(memory_id).value
    subject = {
        "memory_id": memory.id,
        "version": int(memory.version),
        "type": memory.type.value,
        "content_sha256": _sha256(memory.content),
        "tenant_id": memory.tenant_id,
        "scope": memory.scope.value,
        "security_class": memory.security_class.value,
        "origin": {"store_id": fabric.store_id,
                   "created_by_sha256": _sha256(memory.provenance.created_by),
                   "method": memory.provenance.method.value,
                   "federation_root": dict(root) if isinstance(root, Mapping) else None},
        "revision": {"seq": int(seq), "chain_digest": chain_digest},
        "recorded_at_ms": int(memory.created_at),
        "valid_time": {"valid_from": memory.valid_from, "valid_to": memory.valid_to},
        "derivation": derivation,
        "policy_digest": policy_digest,
        "receipt_refs": _receipt_refs(fabric, memory_id, memory.tenant_id),
        "correction_status": {
            "lifecycle_state": lifecycle,
            "latest_version": int(memory.version),
            "withdrawn": lifecycle in ("quarantined", "deprecated", "deleted"),
            "erased": False,
        },
    }
    return subject, memory if memory.security_class is not SecurityClass.RESTRICTED else None


class Issuer:
    """Signs passports and revocation lists for one issuer key."""

    def __init__(self, issuer_id: str, key_id: str, private_key: bytes, *,
                 clock: Callable[[], int] | None = None,
                 nonce: Callable[[], str] | None = None) -> None:
        if not issuer_id or not key_id:
            raise ValueError("issuer_id and key_id are required")
        self.issuer_id = issuer_id
        self.key_id = key_id
        self._key = _crypto().Ed25519PrivateKey.from_private_bytes(private_key)
        self.public_key = public_key_of(private_key)
        self._clock = clock or _now_ms
        self._nonce = nonce or (lambda: secrets.token_hex(16))

    def _sign(self, doc: dict[str, Any]) -> dict[str, Any]:
        doc["signature"] = _b64(self._key.sign(canonical(doc)))
        return doc

    def issue(self, fabric: "MemoryFabric", memory_id: str, *, audience: str,
              ttl_ms: int = 24 * 3600 * 1000, include_content: bool = False,
              content_permission: str | None = None,
              policy_digest: str | None = None) -> dict[str, Any]:
        """A signed passport for the current version of `memory_id`, for `audience`."""
        if not audience:
            raise PassportRefused("NO_AUDIENCE", "a passport is bound to one recipient")
        if not 0 < ttl_ms <= MAX_TTL_MS:
            raise PassportRefused("TTL_TOO_LONG", f"ttl must be in (0, {MAX_TTL_MS}] ms")
        subject, readable = _subject(fabric, memory_id, policy_digest)
        disclosure: dict[str, Any] = {"content": False, "content_permission": None,
                                      "withheld": ["content", "agent_ids", "context",
                                                   "structured"]}
        content: str | None = None
        if include_content:
            if not content_permission:
                raise PassportRefused("PERMISSION_REQUIRED",
                                      "content leaves only under a named permission")
            if readable is None:
                raise PassportRefused("RESTRICTED_CONTENT",
                                      "restricted-class content is never exported")
            if subject["correction_status"]["withdrawn"]:
                raise PassportRefused("WITHDRAWN", "withdrawn content is not exported")
            content = readable.content
            disclosure = {"content": True, "content_permission": content_permission,
                          "withheld": ["agent_ids", "context", "structured"]}
        now = int(self._clock())
        doc: dict[str, Any] = {
            "format": FORMAT,
            "passport_id": "pp_" + self._nonce(),
            "issuer": {"issuer_id": self.issuer_id, "key_id": self.key_id,
                       "algorithm": ALGORITHM},
            "audience": audience,
            "issued_at_ms": now,
            "not_before_ms": now,
            "expires_at_ms": now + int(ttl_ms),
            "subject": subject,
            "disclosure": disclosure,
        }
        if content is not None:
            doc["content"] = content
        return self._sign(doc)

    def revocations(self, passport_ids: Iterable[str], *, sequence: int,
                    revoked_keys: Iterable[str] = ()) -> dict[str, Any]:
        """A signed revocation list. Higher `sequence` supersedes lower."""
        return self._sign({
            "format": REVOCATION_FORMAT, "issuer_id": self.issuer_id, "key_id": self.key_id,
            "algorithm": ALGORITHM, "sequence": int(sequence),
            "issued_at_ms": int(self._clock()),
            "revoked_passports": sorted(set(passport_ids)),
            "revoked_keys": sorted(set(revoked_keys)),
        })


# --------------------------------------------------------------------------- verifying


@dataclass
class Verification:
    status: str
    checks: dict[str, str]
    reasons: list[str]
    freshness: dict[str, Any]
    passport_id: str | None = None
    issuer_id: str | None = None

    @property
    def valid(self) -> bool:
        return self.status != INVALID

    def to_json(self) -> dict[str, Any]:
        return {"status": self.status, "valid": self.valid, "checks": dict(self.checks),
                "reasons": list(self.reasons), "freshness": dict(self.freshness),
                "passport_id": self.passport_id, "issuer_id": self.issuer_id, "note": NOTE}


def _verify_sig(public_key: bytes, doc: Mapping[str, Any]) -> bool:
    from cryptography.exceptions import InvalidSignature

    try:
        _crypto().Ed25519PublicKey.from_public_bytes(public_key).verify(
            _unb64(doc.get("signature")), canonical(doc))
    except (InvalidSignature, ValueError, PassportRefused):
        return False
    return True


def _latest_revocations(trust: TrustStore, issuer_id: str,
                        lists: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    best: Mapping[str, Any] | None = None
    for doc in lists:
        if doc.get("format") != REVOCATION_FORMAT or doc.get("issuer_id") != issuer_id:
            continue
        key = trust.find(issuer_id, str(doc.get("key_id")))
        if key is None or key.revoked_at_ms is not None or not _verify_sig(key.public_key, doc):
            continue  # an unverifiable list is ignored, never trusted
        if best is None or int(doc.get("sequence", -1)) > int(best.get("sequence", -1)):
            best = doc
    return best


_REQUIRED = ("format", "passport_id", "issuer", "audience", "issued_at_ms", "not_before_ms",
             "expires_at_ms", "subject", "disclosure", "signature")


def verify(doc: Mapping[str, Any], trust: TrustStore, *, audience: str,
           now_ms: int | None = None, revocations: Sequence[Mapping[str, Any]] | None = None,
           max_revocation_age_ms: int = DEFAULT_REVOCATION_MAX_AGE_MS,
           replay: "ReplayGuard | None" = None) -> Verification:
    """Check a passport independently on every axis; never raises for a bad passport.

    `status` is `valid` only when every check passed and a current revocation
    list from the issuer was supplied. Without one (offline), a passport that
    passes every other check is `valid_offline`, and `freshness` says so.
    """
    _crypto()
    now = _now_ms() if now_ms is None else int(now_ms)
    checks: dict[str, str] = {}
    reasons: list[str] = []
    freshness: dict[str, Any] = {"revocation": "unavailable", "checked_at_ms": now}

    def fail(check: str, code: str) -> Verification:
        checks[check] = "fail"
        reasons.append(code)
        return Verification(INVALID, checks, reasons, freshness,
                            str(doc.get("passport_id")) if isinstance(doc, Mapping) else None,
                            _issuer_id(doc))

    if not isinstance(doc, Mapping):
        return fail("format", "MALFORMED")
    try:
        size = len(canonical(doc))
    except (PassportRefused, TypeError, ValueError):
        return fail("format", "MALFORMED")
    if size > MAX_BYTES:
        return fail("format", "TOO_LARGE")
    if doc.get("format") != FORMAT:
        return fail("format", "UNSUPPORTED_VERSION")
    if any(k not in doc for k in _REQUIRED) or not isinstance(doc.get("issuer"), Mapping) \
            or not isinstance(doc.get("subject"), Mapping):
        return fail("format", "MALFORMED")
    for k in ("issued_at_ms", "not_before_ms", "expires_at_ms"):
        if not isinstance(doc[k], int) or isinstance(doc[k], bool):
            return fail("format", "MALFORMED")
    checks["format"] = "pass"
    issuer = doc["issuer"]
    if issuer.get("algorithm") != ALGORITHM:
        return fail("algorithm", "ALGORITHM_NOT_ACCEPTED")
    checks["algorithm"] = "pass"
    issuer_id, key_id = str(issuer.get("issuer_id")), str(issuer.get("key_id"))
    if not trust.issuer_keys(issuer_id):
        return fail("issuer", "UNKNOWN_ISSUER")
    key = trust.find(issuer_id, key_id)
    if key is None:
        return fail("issuer", "UNKNOWN_KEY")
    checks["issuer"] = "pass"
    if not _verify_sig(key.public_key, doc):
        return fail("integrity", "BAD_SIGNATURE")
    checks["integrity"] = "pass"
    # Revoked keys, locally or by the issuer's own signed list.
    latest = _latest_revocations(trust, issuer_id, revocations or ())
    if key.revoked_at_ms is not None or (latest and key_id in (latest.get("revoked_keys") or ())):
        return fail("key", "KEY_REVOKED")
    issued = int(doc["issued_at_ms"])
    if issued < key.not_before_ms or (key.not_after_ms is not None and issued > key.not_after_ms):
        return fail("key", "KEY_NOT_VALID_AT_ISSUE")
    checks["key"] = "pass"
    if doc["expires_at_ms"] - doc["not_before_ms"] > MAX_TTL_MS \
            or doc["expires_at_ms"] <= doc["not_before_ms"]:
        return fail("validity", "TTL_TOO_LONG")
    if issued > now + CLOCK_SKEW_MS or int(doc["not_before_ms"]) > now + CLOCK_SKEW_MS:
        return fail("validity", "NOT_YET_VALID")
    if now >= int(doc["expires_at_ms"]):
        return fail("validity", "EXPIRED")
    checks["validity"] = "pass"
    if doc["audience"] != audience:
        return fail("audience", "WRONG_AUDIENCE")
    checks["audience"] = "pass"
    subject = doc["subject"]
    if subject.get("tenant_id") not in key.tenants:
        return fail("authorization", "TENANT_NOT_AUTHORIZED")
    if subject.get("scope") not in key.scopes:
        return fail("authorization", "SCOPE_NOT_AUTHORIZED")
    checks["authorization"] = "pass"
    if "content" in doc:
        disclosure = doc.get("disclosure") or {}
        if not disclosure.get("content") or not disclosure.get("content_permission"):
            return fail("disclosure", "UNDECLARED_CONTENT")
        if not isinstance(doc["content"], str) \
                or _sha256(doc["content"]) != subject.get("content_sha256"):
            return fail("disclosure", "CONTENT_DIGEST_MISMATCH")
    checks["disclosure"] = "pass"
    if replay is not None:
        if replay.seen(str(doc["passport_id"])):
            return fail("replay", "REPLAYED")
        checks["replay"] = "pass"
    if latest is not None:
        age = now - int(latest.get("issued_at_ms", 0))
        freshness = {"revocation": "current" if age <= max_revocation_age_ms else "stale",
                     "list_sequence": int(latest["sequence"]), "list_age_ms": age,
                     "checked_at_ms": now}
        if str(doc["passport_id"]) in (latest.get("revoked_passports") or ()):
            return fail("revocation", "PASSPORT_REVOKED")
        checks["revocation"] = "pass" if freshness["revocation"] == "current" else "unavailable"
    else:
        checks["revocation"] = "unavailable"
    status = VALID if checks["revocation"] == "pass" else VALID_OFFLINE
    if status == VALID_OFFLINE:
        reasons.append("REVOCATION_" + ("STALE" if latest is not None else "UNAVAILABLE"))
    return Verification(status, checks, reasons, freshness, str(doc["passport_id"]), issuer_id)


def _issuer_id(doc: Any) -> str | None:
    if isinstance(doc, Mapping) and isinstance(doc.get("issuer"), Mapping):
        return str(doc["issuer"].get("issuer_id"))
    return None


class ReplayGuard:
    """Passport ids this recipient has already imported, in one SQLite file."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock, self._db:
            self._db.execute("CREATE TABLE IF NOT EXISTS seen (passport_id TEXT PRIMARY KEY, "
                             "issuer_id TEXT NOT NULL, expires_at_ms INTEGER NOT NULL, "
                             "memory_id TEXT)")

    def seen(self, passport_id: str) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM seen WHERE passport_id = ?",
                                    (passport_id,)).fetchone() is not None

    def record(self, passport_id: str, issuer_id: str, expires_at_ms: int,
               memory_id: str | None) -> bool:
        """True if newly recorded; False if it was already there (a replay)."""
        with self._lock, self._db:
            cur = self._db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?, ?, ?)",
                                   (passport_id, issuer_id, int(expires_at_ms), memory_id))
            return cur.rowcount == 1

    def close(self) -> None:
        self._db.close()


# --------------------------------------------------------------------------- importing


def import_passport(fabric: "MemoryFabric", doc: Mapping[str, Any], trust: TrustStore, *,
                    recipient_agent: str, replay: ReplayGuard,
                    revocations: Sequence[Mapping[str, Any]] | None = None,
                    now_ms: int | None = None, tenant_id: str | None = None,
                    require_fresh: bool = False) -> dict[str, Any]:
    """Import the memory a valid passport carries, **quarantined**.

    Refuses (raising `PassportRefused`) when verification fails, when the
    passport carries no content, when the issuer recorded it withdrawn, when
    the local tenant differs from the passport's, or when this store holds a
    durable tombstone for that origin version. `require_fresh=True` also
    refuses an offline-only verification.
    """
    from .model import MemoryType, ProvenanceMethod, SecurityClass

    result = verify(doc, trust, audience=fabric.store_id, now_ms=now_ms,
                    revocations=revocations, replay=replay)
    if not result.valid:
        raise PassportRefused(result.reasons[0], "passport does not verify")
    if require_fresh and result.status != VALID:
        raise PassportRefused(result.reasons[-1], "a current revocation check is required")
    subject = doc["subject"]
    if "content" not in doc:
        raise PassportRefused("NO_CONTENT", "a reference-only passport verifies but cannot "
                                            "be imported")
    status = subject.get("correction_status") or {}
    if status.get("withdrawn") or status.get("erased"):
        raise PassportRefused("WITHDRAWN_AT_ISSUER", "the issuer recorded this memory withdrawn")
    tenant = subject["tenant_id"] if tenant_id is None else tenant_id
    if tenant != subject["tenant_id"]:
        raise PassportRefused("TENANT_MISMATCH", "a passport imports only into its own tenant")
    origin = subject.get("origin") or {}
    if fabric.outbox.blocks_import(str(origin.get("store_id")), str(subject["memory_id"]),
                                   int(subject["version"])):
        raise PassportRefused("TOMBSTONED", "this origin version has a durable tombstone here")
    # Claim the passport id before writing, so two concurrent imports cannot both win.
    if not replay.record(str(doc["passport_id"]), str(result.issuer_id),
                         int(doc["expires_at_ms"]), None):
        raise PassportRefused("REPLAYED", "this passport was already imported")
    context = {"passport": {
        "passport_id": doc["passport_id"], "issuer_id": result.issuer_id,
        "key_id": doc["issuer"]["key_id"], "origin_store": origin.get("store_id"),
        "origin_memory_id": subject["memory_id"], "origin_version": subject["version"],
        "content_sha256": subject["content_sha256"], "verification": result.status,
        "trust": "unverified-claim"}}
    memory_id = fabric.remember(
        agent_id=recipient_agent, content=str(doc["content"]),
        type=MemoryType(subject.get("type", "semantic")), context=context,
        scope=str(subject.get("scope") or "private"),
        method=ProvenanceMethod.IMPORTED,
        security_class=SecurityClass(subject.get("security_class", "internal")),
        auto_activate=False, tenant_id=tenant)
    fabric.quarantine(memory_id, "imported by trust passport; awaiting local trust review",
                      actor=recipient_agent, propagate=False)
    with replay._lock, replay._db:
        replay._db.execute("UPDATE seen SET memory_id = ? WHERE passport_id = ?",
                           (memory_id, str(doc["passport_id"])))
    return {"memory_id": memory_id, "lifecycle_state": fabric.lifecycle_of(memory_id).value,
            "verification": result.to_json(), "note": NOTE}
