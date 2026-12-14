"""The scanner's read contract: what an adapter hands it, and what it must say it cannot.

An adapter turns one memory system's storage into `ScanRecord`s, a page at a
time, and never writes to it. The contract is deliberately small, because the
scanner meets systems that store memories in very different ways. It also asks
each adapter to be honest about what it does *not* provide:

- `SourceInfo.fields_missing`: normalised fields the source does not map. The
  scanner turns a rule that needs one of these into a single NOT_APPLICABLE
  coverage note, instead of reporting a violation on every record.
- `SourceInfo.consistent_snapshot`: whether every page comes from one point in
  time. When it does not, a cross-record finding (a dangling reference, a
  duplicate) may reflect a write that landed mid-scan.
- `SourceInfo.dependencies_instrumented`: whether exposures and decisions are
  recorded at all. Where they are not, "no recorded dependency" is reported as
  unknown, never as safe.
- `SourceInfo.decisions_instrumented`: whether the source holds decision records
  with explicit reliance edges (`decision_records.py`). Exposures say a record
  was placed in context; only a reliance edge says a decision used it. Where
  there are none, the scanner reports that no decision dependency can be read.

`fingerprint()` is the read-only tripwire. The scanner takes it before and after
a scan. A change means the source was written during the scan, by someone. The
report then says the snapshot was not consistent, and a test holds that the
scanner itself is never that someone.
"""

from __future__ import annotations

import json

__stability__ = "beta"

import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Protocol

SCAN_CONTRACT = "memory-fabric.scan-contract.v1"

FIELDS = ("external_id", "revision", "tenant", "namespace", "content", "created_by", "source",
          "state", "created_at", "updated_at", "valid_from", "valid_to", "expires_at", "parents")
"""Normalised fields an adapter may supply. Only `external_id` is required."""

# Normalised lifecycle vocabulary (the glossary's) and the states each implies.
LIFECYCLE = ("candidate", "active", "contested", "quarantined", "deprecated", "deleted")
SERVABLE = frozenset({"active", "candidate", "contested"})
"""States in which a typical memory system may still return the record."""
WITHDRAWN = frozenset({"quarantined", "deprecated", "deleted"})

DEFAULT_STATE_MAP: Mapping[str, str] = {
    **{s: s for s in LIFECYCLE},
    "live": "active", "enabled": "active", "valid": "active", "current": "active",
    "pending": "candidate", "draft": "candidate", "unreviewed": "candidate",
    "disputed": "contested",
    "withdrawn": "quarantined", "blocked": "quarantined", "suspended": "quarantined",
    "archived": "deprecated", "superseded": "deprecated", "retired": "deprecated",
    "expired": "deprecated", "removed": "deleted", "erased": "deleted", "tombstoned": "deleted",
}


@dataclass(frozen=True)
class RecordRef:
    """Where a record lives: never its content."""

    provider: str
    instance: str
    namespace: str
    tenant: str | None
    external_id: str
    revision: str | None

    def uri(self) -> str:
        rev = f"@{self.revision}" if self.revision is not None else ""
        tenant = self.tenant if self.tenant is not None else "~"
        return f"{self.provider}://{self.instance}/{tenant}/{self.namespace}/{self.external_id}{rev}"

    def to_json(self) -> dict[str, Any]:
        return {"provider": self.provider, "instance": self.instance, "namespace": self.namespace,
                "tenant": self.tenant, "external_id": self.external_id, "revision": self.revision,
                "uri": self.uri()}


@dataclass(frozen=True)
class ScanRecord:
    ref: RecordRef
    content: str | None = None
    """None when the source holds no readable content (sealed, erased, unmapped)."""
    created_by: str | None = None
    source: str | None = None
    raw_state: str | None = None
    state: str | None = None
    """Normalised (`LIFECYCLE`), or None when unmapped; `"unknown"` when unrecognised."""
    created_at: int | None = None
    updated_at: int | None = None
    valid_from: int | None = None
    valid_to: int | None = None
    expires_at: int | None = None
    parents: tuple[str, ...] = ()
    present: frozenset[str] = frozenset()
    """Normalised fields this record actually carried, as opposed to null or absent."""
    timestamp_errors: tuple[str, ...] = ()
    """Fields whose value could not be parsed as a time."""
    extra: Mapping[str, Any] = field(default_factory=dict)
    """Adapter-specific facts (for the native store: exposures, withdrawal basis)."""


@dataclass
class SourceInfo:
    provider: str
    instance: str
    fields_mapped: tuple[str, ...]
    snapshot: str | None = None
    consistent_snapshot: bool = False
    tenant_filtered_at_source: bool = False
    tenant_scope: str | None = None
    """The one tenant the scan was restricted to, or None for all of them. A scoped
    scan cannot see other tenants' records, so it cannot tell a reference into
    another tenant from a reference to nothing."""
    dependencies_instrumented: bool = False
    decisions_instrumented: bool = False
    content_readable: bool = True
    notes: list[str] = field(default_factory=list)

    @property
    def fields_missing(self) -> tuple[str, ...]:
        return tuple(f for f in FIELDS if f not in self.fields_mapped)

    def to_json(self) -> dict[str, Any]:
        return {"provider": self.provider, "instance": self.instance,
                "snapshot": self.snapshot, "consistent_snapshot": self.consistent_snapshot,
                "tenant_filtered_at_source": self.tenant_filtered_at_source,
                "tenant_scope": self.tenant_scope,
                "dependencies_instrumented": self.dependencies_instrumented,
                "decisions_instrumented": self.decisions_instrumented,
                "content_readable": self.content_readable,
                "fields_mapped": list(self.fields_mapped),
                "fields_missing": list(self.fields_missing), "notes": list(self.notes)}


@dataclass
class Page:
    records: list[ScanRecord]
    next_cursor: str | None
    malformed: list[str] = field(default_factory=list)
    """Rows that could not be read as a record at all, by position only."""


class ReadAdapter(Protocol):
    def info(self) -> SourceInfo: ...
    def page(self, cursor: str | None, limit: int) -> Page: ...
    def fingerprint(self) -> str: ...
    def close(self) -> None: ...


class SourceError(Exception):
    """The source cannot be read as configured: missing, unreadable or mis-mapped."""


# --- mapping ---------------------------------------------------------------

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class Mapping_:
    """How a source's fields map onto `FIELDS`; dotted paths reach nested keys."""

    fields: Mapping[str, str]
    state_map: Mapping[str, str]
    namespace: str = "default"
    explicit: bool = True
    """False for the identity mapping used when none is given. The scanner then
    counts a field as mapped only if some record actually carries it, because
    an absent field and an unmapped one look the same in a file."""

    @staticmethod
    def from_json(data: Mapping[str, Any] | None) -> "Mapping_":
        data = dict(data or {})
        unknown = set(data) - {"fields", "state_map", "namespace"}
        if unknown:
            raise SourceError(f"unknown mapping keys: {sorted(unknown)}")
        fields = dict(data.get("fields") or {f: f for f in FIELDS})
        bad = set(fields) - set(FIELDS)
        if bad:
            raise SourceError(f"mapping names unknown fields {sorted(bad)}; known: {list(FIELDS)}")
        if "external_id" not in fields:
            raise SourceError("mapping must name external_id")
        states = {**DEFAULT_STATE_MAP,
                  **{str(k).lower(): str(v) for k, v in (data.get("state_map") or {}).items()}}
        bad_states = {v for v in states.values() if v not in LIFECYCLE}
        if bad_states:
            raise SourceError(f"state_map targets must be one of {LIFECYCLE}: {sorted(bad_states)}")
        return Mapping_(fields=fields, state_map=states,
                        namespace=str(data.get("namespace") or "default"),
                        explicit="fields" in data)

    def sql_columns(self) -> dict[str, str]:
        """Field → column, refusing anything that is not a plain identifier."""
        for name, column in self.fields.items():
            if not _IDENT.match(column):
                raise SourceError(f"column for {name!r} is not a plain identifier: {column!r}")
        return dict(self.fields)


def dig(row: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    """(present, value) at a dotted path; present is False for absent and for null."""
    value: Any = row
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return False, None
        value = value[part]
    if value is None or value == "":
        return False, None
    return True, value


def parse_time(value: Any) -> tuple[int | None, bool]:
    """(epoch ms, ok). Accepts epoch s or ms (int/float/numeric str) and ISO-8601."""
    if value is None:
        return None, True
    if isinstance(value, bool):
        return None, False
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        try:
            number = float(text)
        except ValueError:
            try:
                parsed = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None, False
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=_dt.timezone.utc)
            return int(parsed.timestamp() * 1000), True
    else:
        return None, False
    if number != number or number < 0:  # NaN or negative
        return None, False
    # Seconds below ~1e11 (year 5138), milliseconds above.
    return int(number * 1000) if number < 1e11 else int(number), True


def normalise(row: Mapping[str, Any], mapping: Mapping_, *, provider: str, instance: str,
              extra: Mapping[str, Any] | None = None) -> ScanRecord:
    """One source row as a `ScanRecord`. Raises `SourceError` without an id."""
    got: dict[str, Any] = {}
    present: set[str] = set()
    for name, path in mapping.fields.items():
        ok, value = dig(row, path)
        if ok:
            got[name] = value
            present.add(name)
    if "external_id" not in got:
        raise SourceError("row has no external_id")
    times: dict[str, int | None] = {}
    errors: list[str] = []
    for name in ("created_at", "updated_at", "valid_from", "valid_to", "expires_at"):
        ms, ok = parse_time(got.get(name))
        times[name] = ms
        if not ok:
            errors.append(name)
    raw_state = str(got["state"]) if "state" in got else None
    state = None
    if raw_state is not None:
        state = mapping.state_map.get(raw_state.strip().lower(), "unknown")
    parents_raw = got.get("parents")
    parents: tuple[str, ...]
    if isinstance(parents_raw, str) and parents_raw.lstrip().startswith("["):
        # A JSON array held in a text column (SQLite, Postgres text, a JSONL string): decode
        # it here so every adapter reads it the same way. Undecodable text stays as written.
        try:
            parents_raw = json.loads(parents_raw)
        except ValueError:
            pass
    if parents_raw is None:
        parents = ()
    elif isinstance(parents_raw, str):
        parents = tuple(p.strip() for p in parents_raw.split(",") if p.strip())
    elif isinstance(parents_raw, Iterable):
        parents = tuple(str(p[0] if isinstance(p, (list, tuple)) and p else p) for p in parents_raw)
    else:
        parents = (str(parents_raw),)
    content = got.get("content")
    return ScanRecord(
        ref=RecordRef(provider=provider, instance=instance,
                      namespace=str(got.get("namespace") or mapping.namespace),
                      tenant=str(got["tenant"]) if "tenant" in got else None,
                      external_id=str(got["external_id"]),
                      revision=str(got["revision"]) if "revision" in got else None),
        content=content if isinstance(content, str) else (None if content is None else str(content)),
        created_by=str(got["created_by"]) if "created_by" in got else None,
        source=str(got["source"]) if "source" in got else None,
        raw_state=raw_state, state=state,
        created_at=times["created_at"], updated_at=times["updated_at"],
        valid_from=times["valid_from"], valid_to=times["valid_to"],
        expires_at=times["expires_at"], parents=parents,
        present=frozenset(present), timestamp_errors=tuple(errors), extra=dict(extra or {}))
