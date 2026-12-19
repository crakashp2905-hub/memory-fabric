"""Memory policy as code: declarative, versioned bundles compiled to the existing rules.

A policy bundle is a JSON document (schema ``memory-fabric.policy/1``) that
says how memories may be trusted and acted on: how many independent origins
evidence needs, the lowest source trust it may have, whether it must be fresh,
who approves, which agent may call which tool, how new memories are reviewed,
how conflicts and corrections are handled and how long withdrawn memories are
kept. It is data. Nothing in it is executed: there are no expressions,
templates or references to code, and the loader is `json` with a duplicate-key
check, never `eval`, `pickle` or YAML.

**One engine.** A bundle compiles to the structures the gate and the store
already enforce — `actions.ActionPolicy` / `actions.ToolRule` and the
`MemoryFabric` keyword settings — and nothing else. There is no second
authorisation path: an `ActionGate` built from a compiled policy is the same
gate, with the same fail-closed order (`actions.py`).

**What a bundle cannot do.** Validation refuses, with a machine-readable code,
anything that would weaken an invariant the gate or the store holds by
default (``weakens_invariant``): a protected tool turned unprotected, evidence
accepted from untrusted origins, fewer than one independent source, required
checks removed, hostile-source withholding turned off, retention protections
dropped, or an approver who is also an agent. Tenant isolation, the action
fence and erasure are not configurable here at all.

**Precedence.** Several bundles can apply to one tenant: global ones and ones
scoped to the tenant. They are merged *deny-overrides*: for every setting the
strictest value wins, tool grants and approver lists intersect, and a tool or
grant any applicable bundle omits stays as the others say. Within one bundle a
setting can be given only once (a duplicated JSON key is
``ambiguous_precedence``), and there are no priorities to tie-break, so the
merge is a pure function of the set of bundles: the same bundles in any order
compile to the same policy and the same digest. `explain` names, for each
setting, the bundle that decided it.

**Lifecycle.** `PolicyRegistry` keeps every revision in a SQLite file:
propose → approve (by someone other than the proposer, from the registry's
approver list) → active, with the previous revision superseded. A rollback is
a new revision carrying old content, approved like any other. Each activation
is signed (HMAC-SHA256 over the bundle digest with the host's key); a revision
whose signature does not verify, or whose ``expires_at`` has passed, makes
`action_policy` raise `PolicyError` instead of falling back to anything more
permissive.

**Binding.** The compiled `ActionPolicy.policy_id` is
``pac/1:<name>@<revision>+...:<digest>``. The gate records it on every
decision (`ActionGated.policy_id`) and execution receipt
(`ActionAttempted`/`ActionExecuted.policy_version`), and folds it into every
grant it issues, so a grant issued under one policy is refused under another
(`grant_binding_mismatch`): pending actions are re-validated by construction
when the policy changes. `preview` lists the unused, unexpired grants a
change would void.
"""

from __future__ import annotations

__stability__ = "experimental"

import hashlib
import hmac
import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

SCHEMA = "memory-fabric.policy/1"
POLICY_ID_PREFIX = "pac/1"

# Refusal codes. Stable strings: an operator or a CI job filters on them.
MALFORMED = "malformed_policy"
UNKNOWN_SCHEMA = "unknown_policy_schema"
UNKNOWN_FIELD = "unknown_field"
MISSING_FIELD = "missing_field"
INVALID_TYPE = "invalid_type"
INVALID_VALUE = "invalid_value"
INVALID_DURATION = "invalid_duration"
UNDEFINED_TOOL = "undefined_tool"
AMBIGUOUS_PRECEDENCE = "ambiguous_precedence"
WEAKENS_INVARIANT = "weakens_invariant"
SELF_APPROVAL = "self_approval"
EXPIRED = "policy_expired"
SIGNATURE_INVALID = "policy_signature_invalid"
NOT_APPROVED = "policy_not_approved"
NO_ACTIVE_POLICY = "no_active_policy"
STALE_REVISION = "stale_revision"
LOOSENING_NOT_ACKNOWLEDGED = "loosening_not_acknowledged"

_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,127}$")
_DURATION = re.compile(r"^([1-9][0-9]{0,5})([smhd])$")
_UNIT_S = {"s": 1, "m": 60, "h": 3600, "d": 86_400}

AUTHORITY_LEVELS = ("unverified", "elevated")
"""Accepted ``min_authority`` values, weakest first. ``untrusted`` (the check
turned off) is not among them: a bundle cannot accept untrusted evidence."""
ENCRYPTION_PROFILES = ("default", "production")
DEFAULT_PROTECTED_TAGS = ("critical", "protected", "rare")
"""`RetentionPolicy`'s protected class. A bundle may add tags, never remove these."""


class PolicyError(ValueError):
    """A bundle or registry operation was refused. `code` is machine-readable."""

    def __init__(self, code: str, message: str, path: str = "") -> None:
        super().__init__(f"{code}: {path + ': ' if path else ''}{message}")
        self.code = code
        self.path = path
        self.message = message

    def to_json(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


# --- loading and validation --------------------------------------------------

def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise PolicyError(AMBIGUOUS_PRECEDENCE,
                              f"{key!r} is given twice; a setting can be stated once", key)
        seen[key] = value
    return seen


def loads(text: str | bytes) -> dict[str, Any]:
    """Parse a bundle from JSON text. Data only: a duplicated key is refused."""
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicates,
                          parse_constant=lambda c: (_ for _ in ()).throw(
                              PolicyError(INVALID_VALUE, f"{c} is not a number")))
    except PolicyError:
        raise
    except (ValueError, TypeError) as exc:
        raise PolicyError(MALFORMED, f"not valid JSON ({exc})") from None
    if not isinstance(data, dict):
        raise PolicyError(MALFORMED, "a policy bundle is a JSON object")
    return data


def duration_s(value: Any, path: str) -> int:
    """``"90s"``, ``"15m"``, ``"12h"`` or ``"30d"`` as seconds. Anything else is refused."""
    if not isinstance(value, str):
        raise PolicyError(INVALID_DURATION, "a duration is a string such as \"30d\"", path)
    found = _DURATION.match(value)
    if not found:
        raise PolicyError(INVALID_DURATION,
                          f"{value!r} is not <1-999999><s|m|h|d>, e.g. \"30d\"", path)
    return int(found.group(1)) * _UNIT_S[found.group(2)]


def _timestamp_ms(value: Any, path: str) -> int:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise PolicyError(INVALID_VALUE, "a time is UTC ISO-8601 ending in Z, "
                          "e.g. \"2027-01-01T00:00:00Z\"", path)
    try:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise PolicyError(INVALID_VALUE, f"{value!r} is not YYYY-MM-DDTHH:MM:SSZ", path) from None
    return int(moment.timestamp() * 1000)


def _expect(obj: Any, kind: type | tuple[type, ...], path: str) -> Any:
    # bool is an int in Python; a policy must say what it means.
    if isinstance(obj, bool) and kind in (int, (int,)):
        raise PolicyError(INVALID_TYPE, "expected an integer, got a boolean", path)
    if not isinstance(obj, kind):
        names = kind.__name__ if isinstance(kind, type) else "/".join(k.__name__ for k in kind)
        raise PolicyError(INVALID_TYPE, f"expected {names}, got {type(obj).__name__}", path)
    return obj


def _fields(obj: Any, allowed: Iterable[str], path: str,
            required: Iterable[str] = ()) -> dict[str, Any]:
    _expect(obj, dict, path)
    allowed = set(allowed)
    for key in obj:
        if key not in allowed:
            raise PolicyError(UNKNOWN_FIELD, f"{key!r} is not a field here "
                              f"(allowed: {', '.join(sorted(allowed))})",
                              f"{path}.{key}" if path else key)
    for key in required:
        if key not in obj:
            raise PolicyError(MISSING_FIELD, f"{key!r} is required",
                              f"{path}.{key}" if path else key)
    return obj


def _ids(value: Any, path: str) -> tuple[str, ...]:
    _expect(value, list, path)
    out = []
    for i, item in enumerate(value):
        _expect(item, str, f"{path}[{i}]")
        if not _IDENT.match(item):
            raise PolicyError(INVALID_VALUE, f"{item!r} is not a plain identifier; "
                              "wildcards and patterns are not allowed", f"{path}[{i}]")
        out.append(item)
    if len(set(out)) != len(out):
        raise PolicyError(AMBIGUOUS_PRECEDENCE, "an entry is listed twice", path)
    return tuple(sorted(out))


@dataclass(frozen=True)
class ToolSpec:
    """One tool's requirements, as a bundle states them (defaults filled in)."""

    min_independent_sources: int = 1
    min_authority: str = "unverified"
    required_checks: tuple[str, ...] = ()
    refuse_suspicious: bool = True
    refuse_provisional: bool = False
    require_fresh: bool = False
    requires_human_approval: bool = False
    requires_grant: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"evidence": {"min_independent_sources": self.min_independent_sources,
                             "min_authority": self.min_authority,
                             "required_checks": list(self.required_checks),
                             "refuse_suspicious": self.refuse_suspicious,
                             "refuse_provisional": self.refuse_provisional,
                             "require_fresh": self.require_fresh},
                "approval": {"required": self.requires_human_approval},
                "grant": {"required": self.requires_grant}}


@dataclass(frozen=True)
class StoreSpec:
    review_new_memories: bool = False
    hold_suspicious: bool = True
    recognise_copies: bool = True
    contest_restatements: bool = True
    encryption_profile: str = "default"


@dataclass(frozen=True)
class RetentionSpec:
    deprecated_grace_s: int = 30 * 86_400
    quarantine_grace_s: int = 90 * 86_400
    unused_candidate_s: int = 14 * 86_400
    protected_tags: tuple[str, ...] = DEFAULT_PROTECTED_TAGS


@dataclass(frozen=True)
class PolicyBundle:
    """A validated bundle. Build one with `parse`; its `digest` is over canonical JSON."""

    name: str
    tenants: tuple[str, ...] | None
    """``None`` for a global bundle; otherwise the tenants it applies to."""
    expires_at_ms: int | None
    tools: Mapping[str, ToolSpec]
    agents: Mapping[str, tuple[str, ...]]
    approvers: tuple[str, ...]
    store: StoreSpec | None
    retention: RetentionSpec | None
    description: str = ""
    source: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def digest(self) -> str:
        return canonical_digest(self.source)

    def applies_to(self, tenant_id: str | None) -> bool:
        return self.tenants is None or (tenant_id is not None and tenant_id in self.tenants)


def canonical_digest(data: Mapping[str, Any]) -> str:
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def _bool(obj: Mapping[str, Any], key: str, default: bool, path: str) -> bool:
    if key not in obj:
        return default
    return bool(_expect(obj[key], bool, f"{path}.{key}"))


def _tool(name: str, raw: Any, path: str) -> ToolSpec:
    from .certificates import ALWAYS, KNOWN_CHECKS

    if not _IDENT.match(name):
        raise PolicyError(INVALID_VALUE, f"tool name {name!r} must be a plain identifier; "
                          "wildcards and patterns are not allowed", path)
    _fields(raw, ("protected", "evidence", "approval", "grant"), path)
    if "protected" in raw:
        if _expect(raw["protected"], bool, f"{path}.protected") is not True:
            raise PolicyError(WEAKENS_INVARIANT, "a tool in a policy is protected; leave "
                              "a tool that acts on no memory out of the policy", f"{path}.protected")
    evidence = _fields(raw.get("evidence", {}),
                       ("min_independent_sources", "min_authority", "required_checks",
                        "refuse_suspicious", "refuse_provisional", "require_fresh"),
                       f"{path}.evidence")
    sources = evidence.get("min_independent_sources", 1)
    _expect(sources, int, f"{path}.evidence.min_independent_sources")
    if sources < 1:
        raise PolicyError(WEAKENS_INVARIANT, "evidence needs at least one independent source",
                          f"{path}.evidence.min_independent_sources")
    if sources > 20:
        raise PolicyError(INVALID_VALUE, "more than 20 independent sources cannot be met",
                          f"{path}.evidence.min_independent_sources")
    authority = evidence.get("min_authority", "unverified")
    _expect(authority, str, f"{path}.evidence.min_authority")
    if authority == "untrusted":
        raise PolicyError(WEAKENS_INVARIANT, "accepting untrusted evidence turns the "
                          "origin-bound authority check off", f"{path}.evidence.min_authority")
    if authority not in AUTHORITY_LEVELS:
        raise PolicyError(INVALID_VALUE, f"min_authority is one of {', '.join(AUTHORITY_LEVELS)}",
                          f"{path}.evidence.min_authority")
    checks = _ids(evidence.get("required_checks", []), f"{path}.evidence.required_checks")
    for i, check in enumerate(checks):
        if check not in KNOWN_CHECKS:
            raise PolicyError(INVALID_VALUE, f"{check!r} is not a known check "
                              f"({', '.join(sorted(KNOWN_CHECKS))})",
                              f"{path}.evidence.required_checks[{i}]")
    extra = tuple(c for c in checks if c not in ALWAYS)
    if not _bool(evidence, "refuse_suspicious", True, f"{path}.evidence"):
        raise PolicyError(WEAKENS_INVARIANT, "acting on evidence the store rates suspicious "
                          "(a corrected value restated, a contradicted fact) is not "
                          "configurable", f"{path}.evidence.refuse_suspicious")
    approval = _fields(raw.get("approval", {}), ("required",), f"{path}.approval")
    grant = _fields(raw.get("grant", {}), ("required",), f"{path}.grant")
    return ToolSpec(
        min_independent_sources=sources, min_authority=authority, required_checks=extra,
        refuse_suspicious=True,
        refuse_provisional=_bool(evidence, "refuse_provisional", False, f"{path}.evidence"),
        require_fresh=_bool(evidence, "require_fresh", False, f"{path}.evidence"),
        requires_human_approval=_bool(approval, "required", False, f"{path}.approval"),
        requires_grant=_bool(grant, "required", False, f"{path}.grant"),
    )


def _store(raw: Any) -> StoreSpec:
    _fields(raw, ("review_new_memories", "hold_suspicious", "withhold_hostile_sources",
                  "recognise_copies", "contest_restatements", "encryption_profile"), "store")
    if "withhold_hostile_sources" in raw:
        if _expect(raw["withhold_hostile_sources"], bool,
                   "store.withhold_hostile_sources") is not True:
            raise PolicyError(WEAKENS_INVARIANT, "memories from a source caught injecting "
                              "stay withheld", "store.withhold_hostile_sources")
    profile = raw.get("encryption_profile", "default")
    _expect(profile, str, "store.encryption_profile")
    if profile not in ENCRYPTION_PROFILES:
        raise PolicyError(INVALID_VALUE, f"encryption_profile is one of "
                          f"{', '.join(ENCRYPTION_PROFILES)}", "store.encryption_profile")
    return StoreSpec(
        review_new_memories=_bool(raw, "review_new_memories", False, "store"),
        hold_suspicious=_bool(raw, "hold_suspicious", True, "store"),
        recognise_copies=_bool(raw, "recognise_copies", True, "store"),
        contest_restatements=_bool(raw, "contest_restatements", True, "store"),
        encryption_profile=profile,
    )


def _retention(raw: Any) -> RetentionSpec:
    _fields(raw, ("deprecated_grace", "quarantine_grace", "unused_candidate",
                  "protected_tags"), "retention")
    spec = RetentionSpec()
    values: dict[str, Any] = {}
    for key, attr in (("deprecated_grace", "deprecated_grace_s"),
                      ("quarantine_grace", "quarantine_grace_s"),
                      ("unused_candidate", "unused_candidate_s")):
        if key in raw:
            seconds = duration_s(raw[key], f"retention.{key}")
            if seconds < 86_400:
                raise PolicyError(WEAKENS_INVARIANT, "a grace period shorter than one day "
                                  "leaves no time to notice a wrong deletion",
                                  f"retention.{key}")
            values[attr] = seconds
    tags = spec.protected_tags
    if "protected_tags" in raw:
        tags = _ids(raw["protected_tags"], "retention.protected_tags")
        missing = sorted(set(DEFAULT_PROTECTED_TAGS) - set(tags))
        if missing:
            raise PolicyError(WEAKENS_INVARIANT, "the protected class can be extended, "
                              f"not reduced; missing {', '.join(missing)}",
                              "retention.protected_tags")
    return RetentionSpec(**values, protected_tags=tags)


def parse(data: Mapping[str, Any] | str | bytes) -> PolicyBundle:
    """Validate a bundle. Raises `PolicyError` with the first problem found."""
    if isinstance(data, (str, bytes)):
        data = loads(data)
    if not isinstance(data, Mapping):
        raise PolicyError(MALFORMED, "a policy bundle is a JSON object")
    data = dict(data)
    schema = data.get("schema")
    if schema != SCHEMA:
        raise PolicyError(UNKNOWN_SCHEMA, f"schema must be {SCHEMA!r}; got {schema!r}", "schema")
    _fields(data, ("schema", "name", "description", "scope", "expires_at", "tools",
                   "agents", "approvers", "store", "retention"), "", required=("schema", "name"))
    name = _expect(data["name"], str, "name")
    if not _NAME.match(name):
        raise PolicyError(INVALID_VALUE, "name is lower-case letters, digits, . _ - "
                          "(at most 64)", "name")
    description = _expect(data.get("description", ""), str, "description")
    if len(description) > 2000:
        raise PolicyError(INVALID_VALUE, "description is at most 2000 characters", "description")
    scope = data.get("scope", "global")
    tenants: tuple[str, ...] | None
    if scope == "global":
        tenants = None
    else:
        _fields(scope, ("tenants",), "scope", required=("tenants",))
        tenants = _ids(scope["tenants"], "scope.tenants")
        if not tenants:
            raise PolicyError(INVALID_VALUE, "a scoped bundle names at least one tenant",
                              "scope.tenants")
    expires = (_timestamp_ms(data["expires_at"], "expires_at")
               if "expires_at" in data else None)
    tools_raw = _expect(data.get("tools", {}), dict, "tools")
    tools = {tool: _tool(tool, raw, f"tools.{tool}") for tool, raw in sorted(tools_raw.items())}
    agents_raw = _expect(data.get("agents", {}), dict, "agents")
    agents: dict[str, tuple[str, ...]] = {}
    for agent, granted in sorted(agents_raw.items()):
        if not _IDENT.match(agent):
            raise PolicyError(INVALID_VALUE, f"agent id {agent!r} must be a plain identifier",
                              f"agents.{agent}")
        agents[agent] = _ids(granted, f"agents.{agent}")
    approvers = _ids(data.get("approvers", []), "approvers")
    bundle = PolicyBundle(
        name=name, tenants=tenants, expires_at_ms=expires, tools=tools, agents=agents,
        approvers=approvers,
        store=_store(data["store"]) if "store" in data else None,
        retention=_retention(data["retention"]) if "retention" in data else None,
        description=description, source=data,
    )
    _check_references([bundle], {t for t in tools})
    return bundle


def _check_references(bundles: Sequence[PolicyBundle], defined: set[str]) -> None:
    for bundle in bundles:
        for agent, granted in bundle.agents.items():
            for tool in granted:
                if tool not in defined:
                    raise PolicyError(UNDEFINED_TOOL, f"{agent} is granted {tool!r}, "
                                      "which no applicable bundle defines",
                                      f"{bundle.name}:agents.{agent}")
    approvers = {a for b in bundles for a in b.approvers}
    acting = {a for b in bundles for a, granted in b.agents.items() if granted}
    both = sorted(approvers & acting)
    if both:
        raise PolicyError(SELF_APPROVAL, f"{', '.join(both)} would approve actions while "
                          "also holding tool grants; an approver is never an acting agent",
                          "approvers")


# --- merging and compiling ----------------------------------------------------

@dataclass(frozen=True)
class EffectivePolicy:
    """The merged, deny-overrides view of every bundle that applies to one tenant."""

    tenant_id: str | None
    bundles: tuple[tuple[str, int, str], ...]
    """(name, revision, digest) of every bundle merged, sorted by name."""
    tools: Mapping[str, ToolSpec]
    agents: Mapping[str, tuple[str, ...]]
    approvers: tuple[str, ...]
    store: StoreSpec
    retention: RetentionSpec
    decided_by: Mapping[str, tuple[str, ...]]
    """Setting path → the bundles whose value it took (`explain`)."""

    @property
    def digest(self) -> str:
        return canonical_digest(self.to_json(include_bundles=False))

    @property
    def policy_id(self) -> str:
        names = "+".join(f"{n}@{r}" for n, r, _ in self.bundles) or "none"
        return f"{POLICY_ID_PREFIX}:{names}:{self.digest[:16]}"

    def to_json(self, include_bundles: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "tenant_id": self.tenant_id,
            "tools": {name: spec.to_json() for name, spec in sorted(self.tools.items())},
            "agents": {a: list(t) for a, t in sorted(self.agents.items())},
            "approvers": list(self.approvers),
            "store": dict(vars(self.store)),
            "retention": {**vars(self.retention),
                          "protected_tags": list(self.retention.protected_tags)},
        }
        if include_bundles:
            out["bundles"] = [{"name": n, "revision": r, "digest": d} for n, r, d in self.bundles]
            out["policy_id"] = self.policy_id
            out["digest"] = self.digest
        return out


_STRICT_BOOLS = ("refuse_suspicious", "refuse_provisional", "require_fresh",
                 "requires_human_approval", "requires_grant")


def merge(bundles: Sequence[tuple[PolicyBundle, int]],
          tenant_id: str | None = None) -> EffectivePolicy:
    """Merge the bundles that apply to `tenant_id`, strictest value winning.

    Deterministic: the result depends only on the set of (bundle, revision)
    pairs, not their order.
    """
    applicable = sorted(((b, r) for b, r in bundles if b.applies_to(tenant_id)),
                        key=lambda pair: (pair[0].name, pair[1], pair[0].digest))
    names = [b.name for b, _ in applicable]
    if len(set(names)) != len(names):
        raise PolicyError(AMBIGUOUS_PRECEDENCE, "two revisions of one bundle cannot both "
                          "apply", ",".join(sorted(set(n for n in names if names.count(n) > 1))))
    only = [b for b, _ in applicable]
    defined = {t for b in only for t in b.tools}
    _check_references(only, defined)
    decided: dict[str, list[str]] = {}

    def note(path: str, who: str, replace_: bool) -> None:
        if replace_:
            decided[path] = [who]
        else:
            decided.setdefault(path, []).append(who)

    tools: dict[str, ToolSpec] = {}
    for tool in sorted(defined):
        merged: dict[str, Any] = {}
        for bundle in only:
            spec = bundle.tools.get(tool)
            if spec is None:
                continue
            for key in _STRICT_BOOLS:
                value = getattr(spec, key)
                if key not in merged or (value and not merged[key]):
                    merged[key] = value
                    note(f"tools.{tool}.{key}", bundle.name, True)
                elif value == merged[key]:
                    note(f"tools.{tool}.{key}", bundle.name, False)
            for key, rank in (("min_independent_sources", lambda v: v),
                              ("min_authority", AUTHORITY_LEVELS.index)):
                value = getattr(spec, key)
                if key not in merged or rank(value) > rank(merged[key]):
                    merged[key] = value
                    note(f"tools.{tool}.{key}", bundle.name, True)
                elif value == merged[key]:
                    note(f"tools.{tool}.{key}", bundle.name, False)
            checks = set(merged.get("required_checks", ())) | set(spec.required_checks)
            merged["required_checks"] = tuple(sorted(checks))
            if spec.required_checks:
                note(f"tools.{tool}.required_checks", bundle.name, False)
        tools[tool] = ToolSpec(**merged)

    agents: dict[str, tuple[str, ...]] = {}
    for agent in sorted({a for b in only for a in b.agents}):
        allowed: set[str] | None = None
        for bundle in only:
            if agent in bundle.agents:
                granted = set(bundle.agents[agent])
                allowed = granted if allowed is None else allowed & granted
                note(f"agents.{agent}", bundle.name, False)
        agents[agent] = tuple(sorted(allowed or ()))

    approvers: set[str] | None = None
    for bundle in only:
        if bundle.approvers:
            approvers = (set(bundle.approvers) if approvers is None
                         else approvers & set(bundle.approvers))
            note("approvers", bundle.name, False)

    store = StoreSpec()
    store_values = dict(vars(store))
    for bundle in only:
        if bundle.store is None:
            continue
        for key, value in vars(bundle.store).items():
            if key == "encryption_profile":
                if ENCRYPTION_PROFILES.index(value) > ENCRYPTION_PROFILES.index(store_values[key]):
                    store_values[key] = value
                    note(f"store.{key}", bundle.name, True)
            elif value and not store_values[key]:
                store_values[key] = value
                note(f"store.{key}", bundle.name, True)

    retention_values = dict(vars(RetentionSpec()))
    for bundle in only:
        if bundle.retention is None:
            continue
        for key, value in vars(bundle.retention).items():
            if key == "protected_tags":
                union = tuple(sorted(set(retention_values[key]) | set(value)))
                if union != retention_values[key]:
                    note(f"retention.{key}", bundle.name, False)
                retention_values[key] = union
            elif value > retention_values[key]:
                # Deny-overrides for deletion: the longer grace keeps a record longer.
                retention_values[key] = value
                note(f"retention.{key}", bundle.name, True)

    return EffectivePolicy(
        tenant_id=tenant_id,
        bundles=tuple((b.name, r, b.digest) for b, r in applicable),
        tools=tools, agents=agents, approvers=tuple(sorted(approvers or ())),
        store=StoreSpec(**store_values), retention=RetentionSpec(**retention_values),
        decided_by={k: tuple(v) for k, v in sorted(decided.items())},
    )


def compile_action_policy(effective: EffectivePolicy) -> Any:
    """The `actions.ActionPolicy` the gate enforces. The only output the gate reads."""
    from .actions import ActionPolicy, ToolRule
    from .certificates import ALWAYS

    tools = {
        name: ToolRule(
            name, protected=True,
            required_checks=tuple(dict.fromkeys([*ALWAYS, *spec.required_checks])),
            min_independent_sources=spec.min_independent_sources,
            requires_human_approval=spec.requires_human_approval,
            min_authority=spec.min_authority, requires_grant=spec.requires_grant,
            refuse_suspicious=spec.refuse_suspicious, require_fresh=spec.require_fresh,
            refuse_provisional=spec.refuse_provisional)
        for name, spec in effective.tools.items()
    }
    return ActionPolicy(tools=tools,
                        grants={a: frozenset(t) for a, t in effective.agents.items()},
                        approvers=frozenset(effective.approvers),
                        policy_id=effective.policy_id)


def compile_store_settings(effective: EffectivePolicy) -> dict[str, Any]:
    """`MemoryFabric` keyword arguments for the merged store and retention settings."""
    from .governance.retention import RetentionPolicy

    store, keep = effective.store, effective.retention
    return {
        "auto_activate": not store.review_new_memories,
        "hold_suspicious": store.hold_suspicious,
        "withhold_hostile_sources": True,
        "recognise_copies": store.recognise_copies,
        "contest_restatements": store.contest_restatements,
        **({"crypto_profile": "production"} if store.encryption_profile == "production" else {}),
        "retention": RetentionPolicy(
            deprecated_grace_days=keep.deprecated_grace_s // 86_400,
            quarantine_grace_days=keep.quarantine_grace_s // 86_400,
            unused_candidate_days=keep.unused_candidate_s // 86_400,
            protected_tags=frozenset(keep.protected_tags)),
    }


def explain(effective: EffectivePolicy, tool: str | None = None) -> list[dict[str, Any]]:
    """For each setting (optionally one tool's), its value and the bundles that decided it."""
    rows: list[dict[str, Any]] = []
    flat = _flatten(effective.to_json(include_bundles=False))
    for path, value in sorted(flat.items()):
        if path == "tenant_id":
            continue
        if tool is not None and not (path.startswith(f"tools.{tool}.")
                                     or path.startswith("agents.")):
            continue
        key = _decision_key(path)
        rows.append({"setting": path, "value": value,
                     "decided_by": list(effective.decided_by.get(key, ())) or ["default"]})
    return rows


def _decision_key(path: str) -> str:
    parts = path.split(".")
    if parts[0] == "tools" and len(parts) >= 4:
        field_ = parts[-1]
        renamed = {"required": "requires_human_approval" if parts[3] == "approval"
                   else "requires_grant"}.get(field_, field_)
        return f"tools.{parts[1]}.{renamed}"
    return path


def _flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for key, value in data.items():
            out.update(_flatten(value, f"{prefix}.{key}" if prefix else key))
        return out
    return {prefix: data}


# --- diff, preview and simulation ----------------------------------------------

TIGHTENS, LOOSENS, CHANGES = "tightens", "loosens", "changes"


def diff(old: EffectivePolicy | None, new: EffectivePolicy) -> list[dict[str, Any]]:
    """Every setting that differs, with whether the change tightens or loosens it."""
    before = _flatten(old.to_json(include_bundles=False)) if old else {}
    after = _flatten(new.to_json(include_bundles=False))
    rows = []
    for path in sorted(set(before) | set(after)):
        if path == "tenant_id" or before.get(path) == after.get(path):
            continue
        rows.append({"setting": path, "old": before.get(path), "new": after.get(path),
                     "direction": _direction(path, before.get(path), after.get(path))})
    return rows


def _direction(path: str, old: Any, new: Any) -> str:
    leaf = path.rsplit(".", 1)[-1]
    if old is None:
        # A tool or an agent that appears adds permission; a new requirement tightens.
        return LOOSENS if path.startswith("agents.") else TIGHTENS
    if new is None:
        return TIGHTENS if path.startswith("agents.") else LOOSENS
    if leaf == "min_authority":
        return TIGHTENS if AUTHORITY_LEVELS.index(new) > AUTHORITY_LEVELS.index(old) else LOOSENS
    if leaf == "encryption_profile":
        return (TIGHTENS if ENCRYPTION_PROFILES.index(new) > ENCRYPTION_PROFILES.index(old)
                else LOOSENS)
    if isinstance(old, bool) and isinstance(new, bool):
        return TIGHTENS if new else LOOSENS
    if isinstance(old, int) and isinstance(new, int):
        return TIGHTENS if new > old else LOOSENS
    if isinstance(old, list) and isinstance(new, list):
        if path.startswith("agents.") or path == "approvers":
            return TIGHTENS if set(new) < set(old) else (LOOSENS if set(new) > set(old)
                                                         else CHANGES)
        return TIGHTENS if set(new) > set(old) else (LOOSENS if set(new) < set(old) else CHANGES)
    return CHANGES


def loosens(rows: Iterable[Mapping[str, Any]]) -> bool:
    return any(r["direction"] in (LOOSENS, CHANGES) for r in rows)


def pending_grants(fabric: Any) -> list[dict[str, Any]]:
    """Unrevoked, unexpired, unused grants: the pending actions a policy change voids."""
    from . import events as ev

    issued: dict[str, dict[str, Any]] = {}
    revoked: set[str] = set()
    for event in fabric.log.read_types([ev.EventType.GRANT_ISSUED]):
        gid = event.payload.get("grant_id")
        if event.payload.get("revoked"):
            revoked.add(gid)
        elif gid not in issued:
            issued[gid] = {"grant_id": gid, "tool": event.payload.get("tool"),
                           "agent": event.payload.get("agent"),
                           "expires_ms": event.payload.get("expires_ms"),
                           "issued_by": event.agent_id}
    used = {e.payload.get("grant_id") for e in fabric.log.read_types([ev.EventType.ACTION_GATED])
            if e.payload.get("allowed") and e.payload.get("grant_id")}
    now = fabric.now()
    return [g for gid, g in sorted(issued.items())
            if gid not in revoked and gid not in used and now < int(g["expires_ms"] or 0)]


def simulate(fabric: Any, new: EffectivePolicy, *, limit: int | None = None) -> dict[str, Any]:
    """Re-decide recorded gate decisions under `new`, against the store as it is now.

    Reads `ActionGated` events (ids and versions, never content). For each it
    asks what `new` changes: a tool no longer defined or an agent no longer
    granted is refused outright; evidence is re-checked against the new
    origin-trust floor and independent-source count with the same functions
    the gate uses (`authority.of`, `Independence.corroboration`). An approval
    or grant newly required is reported as such: a past decision did not
    record whether one would have been supplied. Nothing is written.
    """
    from . import authority
    from . import events as ev
    from .independence import Independence

    rows = []
    counts = {"same": 0, "would_refuse": 0, "needs_approval_or_grant": 0, "no_longer_refused": 0}
    independence = Independence(fabric)
    events = list(fabric.log.read_types([ev.EventType.ACTION_GATED]))
    if limit is not None:
        events = events[-limit:]
    for event in events:
        p = event.payload
        tool, agent = p.get("tool"), event.agent_id
        was = bool(p.get("allowed"))
        reasons: list[str] = []
        spec = new.tools.get(tool)
        if spec is None:
            reasons.append("unknown_tool")
        elif tool not in new.agents.get(agent, ()):
            reasons.append("tool_not_granted")
        else:
            ids = [str(e[0]) for e in p.get("evidence") or []]
            for memory_id in ids:
                try:
                    if not authority.of(fabric, memory_id).at_least(spec.min_authority):
                        reasons.append("authority_insufficient")
                        break
                except KeyError:
                    reasons.append("evidence_not_found")
                    break
            if ids and not reasons:
                if independence.corroboration(ids).count < spec.min_independent_sources:
                    reasons.append("insufficient_independent_support")
        newly = []
        if spec is not None and not reasons:
            if spec.requires_human_approval:
                newly.append("human_approval_required")
            if spec.requires_grant and not p.get("grant_id"):
                newly.append("grant_required")
        if reasons:
            verdict = "would_refuse" if was else "same"
        elif newly and was:
            verdict = "needs_approval_or_grant"
        elif not was and set(p.get("reason_codes") or ()) <= {
                "unknown_tool", "tool_not_granted", "authority_insufficient",
                "insufficient_independent_support"}:
            verdict = "no_longer_refused"
        else:
            verdict = "same"
        counts[verdict] += 1
        if verdict != "same":
            rows.append({"event_id": event.event_id, "tool": tool, "agent": agent,
                         "tenant_id": p.get("tenant_id"), "was_allowed": was,
                         "was": list(p.get("reason_codes") or ()), "verdict": verdict,
                         "reasons": reasons or newly})
    return {"decisions": len(events), **counts, "changed": rows}


def preview(old: EffectivePolicy | None, new: EffectivePolicy,
            fabric: Any = None) -> dict[str, Any]:
    """Affected scope of replacing `old` by `new`: settings, tools, agents, grants voided."""
    rows = diff(old, new)
    tools = sorted({r["setting"].split(".")[1] for r in rows if r["setting"].startswith("tools.")})
    agents = sorted({r["setting"].split(".")[1] for r in rows
                     if r["setting"].startswith("agents.")})
    out: dict[str, Any] = {
        "old_policy_id": old.policy_id if old else None, "new_policy_id": new.policy_id,
        "tenant_id": new.tenant_id, "changes": rows, "loosens": loosens(rows),
        "tools_affected": tools, "agents_affected": agents,
    }
    if fabric is not None:
        voided = pending_grants(fabric) if (old is None or old.policy_id != new.policy_id) else []
        out["pending_grants_voided"] = voided
        out["simulation"] = simulate(fabric, new)
    return out


# --- the registry ----------------------------------------------------------------

PROPOSED, ACTIVE, SUPERSEDED, REJECTED = "proposed", "active", "superseded", "rejected"

_DDL = """
CREATE TABLE IF NOT EXISTS revisions (
    name TEXT NOT NULL,
    revision INTEGER NOT NULL,
    digest TEXT NOT NULL,
    bundle TEXT NOT NULL,
    status TEXT NOT NULL,
    proposer TEXT NOT NULL,
    proposed_ms INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    approver TEXT,
    decided_ms INTEGER,
    signature TEXT,
    PRIMARY KEY (name, revision)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(frozen=True)
class Revision:
    name: str
    revision: int
    digest: str
    status: str
    proposer: str
    proposed_ms: int
    note: str
    approver: str | None
    decided_ms: int | None
    signature: str | None
    bundle: Mapping[str, Any]

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "revision": self.revision, "digest": self.digest,
                "status": self.status, "proposer": self.proposer,
                "proposed_ms": self.proposed_ms, "note": self.note,
                "approver": self.approver, "decided_ms": self.decided_ms,
                "signed": bool(self.signature)}


class PolicyRegistry:
    """Bundle revisions in one SQLite file: propose, approve, activate, roll back.

    `approvers` are the people allowed to activate a revision; `signing_key`
    signs each activation and verifies it on every read. The key and the
    approver list are the host's configuration, never part of a bundle.
    """

    def __init__(self, path: str | Path, *, signing_key: bytes,
                 approvers: Iterable[str] = (),
                 clock: Callable[[], int] | None = None, read_only: bool = False) -> None:
        if not isinstance(signing_key, (bytes, bytearray)) or len(signing_key) < 16:
            raise ValueError("signing_key is at least 16 bytes")
        self.path = str(path)
        self._key = bytes(signing_key)
        self.approvers = frozenset(approvers)
        self._clock = clock or (lambda: int(time.time() * 1000))
        self.read_only = read_only
        if read_only:
            # A viewer (the dashboard) never creates or changes a registry.
            uri = Path(self.path).resolve().as_uri() + "?mode=ro"
            self._db = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
        else:
            self._db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
            self._db.executescript(_DDL)

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> PolicyRegistry:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def now(self) -> int:
        return int(self._clock())

    # Signatures bind the name, revision and digest, so a row copied to
    # another name or revision does not verify.
    def _sign(self, name: str, revision: int, digest: str) -> str:
        message = f"{SCHEMA}|{name}|{revision}|{digest}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def _row(self, row: tuple[Any, ...]) -> Revision:
        (name, revision, digest, bundle, status, proposer, proposed_ms, note,
         approver, decided_ms, signature) = row
        return Revision(name, revision, digest, status, proposer, proposed_ms, note,
                        approver, decided_ms, signature, json.loads(bundle))

    def history(self, name: str | None = None) -> list[Revision]:
        if name is None:
            rows = self._db.execute("SELECT name, revision, digest, bundle, status, proposer, proposed_ms, note, approver, decided_ms, signature FROM revisions ORDER BY name, revision")
        else:
            rows = self._db.execute("SELECT name, revision, digest, bundle, status, proposer, proposed_ms, note, approver, decided_ms, signature FROM revisions WHERE name = ? "
                                    "ORDER BY revision", (name,))
        return [self._row(r) for r in rows]

    def get(self, name: str, revision: int) -> Revision:
        row = self._db.execute("SELECT name, revision, digest, bundle, status, proposer, proposed_ms, note, approver, decided_ms, signature FROM revisions "
                               "WHERE name = ? AND revision = ?", (name, revision)).fetchone()
        if row is None:
            raise PolicyError(NO_ACTIVE_POLICY, f"no revision {revision} of {name}", name)
        return self._row(row)

    def propose(self, bundle: Mapping[str, Any] | str | bytes, proposer: str,
                note: str = "") -> Revision:
        """Validate and store a bundle as the next revision of its name. Nothing activates."""
        if not proposer:
            raise ValueError("proposer is required")
        parsed = parse(bundle)
        canonical = json.dumps(parsed.source, sort_keys=True, separators=(",", ":"))
        self._db.execute("BEGIN IMMEDIATE")
        try:
            last = self._db.execute("SELECT COALESCE(MAX(revision), 0) FROM revisions "
                                    "WHERE name = ?", (parsed.name,)).fetchone()[0]
            self._db.execute(
                "INSERT INTO revisions (name, revision, digest, bundle, status, proposer, "
                "proposed_ms, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (parsed.name, last + 1, parsed.digest, canonical, PROPOSED, proposer,
                 self.now(), note[:500]))
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        return self.get(parsed.name, last + 1)

    def approve(self, name: str, revision: int, approver: str, *,
                acknowledge_loosening: bool = False, fabric: Any = None) -> Revision:
        """Activate a proposed revision. The approver is listed and is not the proposer.

        A revision that loosens the merged policy for any tenant it touches
        needs `acknowledge_loosening=True`, after a `preview`.
        """
        current = self.get(name, revision)
        if current.status != PROPOSED:
            raise PolicyError(STALE_REVISION, f"{name}@{revision} is {current.status}, "
                              "not proposed", name)
        if approver not in self.approvers:
            raise PolicyError(NOT_APPROVED, f"{approver} is not a policy approver", name)
        if approver == current.proposer:
            raise PolicyError(SELF_APPROVAL, "the proposer cannot approve their own "
                              "revision", name)
        candidate = parse(current.bundle)
        if candidate.expires_at_ms is not None and self.now() >= candidate.expires_at_ms:
            raise PolicyError(EXPIRED, "the revision expired before approval", name)
        others = [(b, r) for b, r in self._active_bundles() if b.name != name]
        scopes = sorted({None, *(candidate.tenants or ())}, key=lambda t: (t is not None, t))
        for tenant in scopes:
            merged_new = merge([*others, (candidate, revision)], tenant)
            if acknowledge_loosening:
                continue
            old = merge(self._active_bundles(), tenant)
            if loosens(diff(old, merged_new)):
                raise PolicyError(LOOSENING_NOT_ACKNOWLEDGED, "this revision loosens the "
                                  f"policy for {tenant or 'global'}; preview it and approve "
                                  "with acknowledge_loosening", name)
        self._db.execute("BEGIN IMMEDIATE")
        try:
            status = self._db.execute("SELECT status FROM revisions WHERE name = ? AND "
                                      "revision = ?", (name, revision)).fetchone()[0]
            if status != PROPOSED:
                raise PolicyError(STALE_REVISION, f"{name}@{revision} changed while "
                                  "approving", name)
            self._db.execute("UPDATE revisions SET status = ? WHERE name = ? AND status = ?",
                             (SUPERSEDED, name, ACTIVE))
            self._db.execute(
                "UPDATE revisions SET status = ?, approver = ?, decided_ms = ?, signature = ? "
                "WHERE name = ? AND revision = ?",
                (ACTIVE, approver, self.now(), self._sign(name, revision, current.digest),
                 name, revision))
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        return self.get(name, revision)

    def reject(self, name: str, revision: int, approver: str, note: str = "") -> Revision:
        current = self.get(name, revision)
        if current.status != PROPOSED:
            raise PolicyError(STALE_REVISION, f"{name}@{revision} is {current.status}", name)
        self._db.execute("UPDATE revisions SET status = ?, approver = ?, decided_ms = ?, "
                         "note = ? WHERE name = ? AND revision = ? AND status = ?",
                         (REJECTED, approver, self.now(), note[:500] or current.note,
                          name, revision, PROPOSED))
        return self.get(name, revision)

    def rollback(self, name: str, to_revision: int, proposer: str) -> Revision:
        """Propose the content of an earlier revision as a new revision. It still needs approval."""
        old = self.get(name, to_revision)
        return self.propose(old.bundle, proposer, note=f"rollback to {name}@{to_revision}")

    def _active_bundles(self) -> list[tuple[PolicyBundle, int]]:
        out = []
        for rev in self.history():
            if rev.status != ACTIVE:
                continue
            expected = self._sign(rev.name, rev.revision, rev.digest)
            if not rev.signature or not hmac.compare_digest(rev.signature, expected):
                raise PolicyError(SIGNATURE_INVALID, f"{rev.name}@{rev.revision} is not "
                                  "signed by this registry's key", rev.name)
            bundle = parse(rev.bundle)
            if bundle.digest != rev.digest:
                raise PolicyError(SIGNATURE_INVALID, f"{rev.name}@{rev.revision} content "
                                  "does not match its signed digest", rev.name)
            if bundle.expires_at_ms is not None and self.now() >= bundle.expires_at_ms:
                raise PolicyError(EXPIRED, f"{rev.name}@{rev.revision} expired; approve a "
                                  "new revision", rev.name)
            out.append((bundle, rev.revision))
        return out

    def effective(self, tenant_id: str | None = None) -> EffectivePolicy:
        """The merged active policy for `tenant_id`. Raises rather than degrade."""
        active = self._active_bundles()
        if not any(b.applies_to(tenant_id) for b, _ in active):
            raise PolicyError(NO_ACTIVE_POLICY, "no active bundle applies to "
                              f"{tenant_id or 'global'}")
        return merge(active, tenant_id)

    def action_policy(self, tenant_id: str | None = None) -> Any:
        return compile_action_policy(self.effective(tenant_id))

    def dry_run(self, bundle: Mapping[str, Any] | str | bytes,
                tenant_id: str | None = None, fabric: Any = None) -> dict[str, Any]:
        """What activating `bundle` would change, without storing anything."""
        candidate = parse(bundle)
        active = self._active_bundles()
        old = merge(active, tenant_id) if any(b.applies_to(tenant_id) for b, _ in active) else None
        last = self._db.execute("SELECT COALESCE(MAX(revision), 0) FROM revisions WHERE "
                                "name = ?", (candidate.name,)).fetchone()[0]
        new = merge([*[(b, r) for b, r in active if b.name != candidate.name],
                     (candidate, last + 1)], tenant_id)
        return {"valid": True, "bundle": candidate.name, "digest": candidate.digest,
                **preview(old, new, fabric)}


# --- templates and migration ------------------------------------------------------

def template(mode: str, tools: Sequence[str] = ("issue_refund",),
             agents: Mapping[str, Sequence[str]] | None = None,
             approvers: Sequence[str] = ()) -> dict[str, Any]:
    """A bundle equivalent to `presets` for `mode` (tested: same `ToolRule`, same settings)."""
    from .presets import _RULE, _STORE, _mode

    rule = _RULE[_mode(mode)]
    store = _STORE[mode]
    evidence: dict[str, Any] = {
        "min_independent_sources": rule.get("min_independent_sources", 1),
        "refuse_suspicious": True,
        "refuse_provisional": rule.get("refuse_provisional", False),
        "require_fresh": rule.get("require_fresh", False),
    }
    bundle: dict[str, Any] = {
        "schema": SCHEMA, "name": f"{mode}-preset",
        "description": f"The {mode} preset (presets.py) as a policy bundle.",
        "tools": {t: {"evidence": dict(evidence)} for t in tools},
        "agents": {a: list(t) for a, t in (agents or {}).items()},
        "store": {"review_new_memories": not store["auto_activate"],
                  "hold_suspicious": store["hold_suspicious"],
                  "withhold_hostile_sources": True,
                  "encryption_profile": store.get("crypto_profile", "default")},
    }
    if approvers:
        bundle["approvers"] = list(approvers)
    return bundle


def from_action_policy(policy: Any, name: str) -> dict[str, Any]:
    """Migrate a hand-built `ActionPolicy` to a bundle. Refuses what a bundle may not say."""
    from .certificates import ALWAYS

    tools: dict[str, Any] = {}
    for tool, rule in sorted(policy.tools.items()):
        if getattr(rule, "requirement_graph", None) is not None or getattr(
                rule, "claim_predicates", None):
            raise PolicyError(INVALID_VALUE, "requirement graphs and claim predicates are "
                              "not expressible in policy/1; keep this tool in code",
                              f"tools.{tool}")
        tools[tool] = {
            "protected": rule.protected,
            "evidence": {"min_independent_sources": rule.min_independent_sources,
                         "min_authority": rule.min_authority,
                         "required_checks": sorted(c for c in rule.required_checks
                                                   if c not in ALWAYS),
                         "refuse_suspicious": rule.refuse_suspicious,
                         "refuse_provisional": rule.refuse_provisional,
                         "require_fresh": rule.require_fresh},
            "approval": {"required": rule.requires_human_approval},
            "grant": {"required": rule.requires_grant},
        }
    bundle = {"schema": SCHEMA, "name": name, "tools": tools,
              "agents": {a: sorted(t) for a, t in sorted(policy.grants.items())},
              "approvers": sorted(policy.approvers)}
    parse(bundle)  # a migrated policy obeys the same rules as a written one
    return bundle


def snapshot(registry: PolicyRegistry, tenant_id: str | None = None,
             fabric: Any = None) -> dict[str, Any]:
    """What the dashboard shows: history, the merged policy or why there is none,
    and for each open proposal the change it would make. Reads only."""
    out: dict[str, Any] = {"history": [r.to_json() for r in registry.history()],
                           "tenant_id": tenant_id}
    try:
        effective = registry.effective(tenant_id)
        out["effective"] = effective.to_json()
        out["explain"] = explain(effective)
    except PolicyError as exc:
        out["effective"] = None
        out["refused"] = exc.to_json()
    proposals = []
    for rev in registry.history():
        if rev.status != PROPOSED:
            continue
        try:
            proposals.append({"revision": rev.to_json(),
                              **registry.dry_run(rev.bundle, tenant_id)})
        except PolicyError as exc:
            proposals.append({"revision": rev.to_json(), "refused": exc.to_json()})
    out["proposals"] = proposals
    if fabric is not None:
        out["pending_grants"] = pending_grants(fabric)
    return out
