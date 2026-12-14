"""The scanner's rules. Each one is deterministic, versioned and content-free in its output.

Per-record rules see one `ScanRecord`. Cross-record rules run once at the end
over a compact `Index` that keeps ids, states, digests and references, never
content, except for the claims of records that name identifiers, which the
contradiction rule needs and which are capped (`Budget`). A cross-record rule
on an incomplete scan reports UNKNOWN instead of a violation, because the
record it could not find may be in the part that was not read.

Rule ids are stable, and a rule's version changes whenever what it reports
changes. Triage state is keyed by finding id, which includes the version, so
old suppressions do not silently carry over to a changed rule.
"""

from __future__ import annotations

__stability__ = "beta"

import hashlib
import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

from ..conflicts import claim, claims_contradict
from ..governance.injection import InjectionDetector
from ..governance.sensitive import SensitiveDataDetector
from .contract import LIFECYCLE, SERVABLE, WITHDRAWN, RecordRef, ScanRecord, SourceInfo
from .findings import NOT_APPLICABLE, SUSPECTED, UNKNOWN, VERIFIED, Evidence, Finding, Rule

DAY_MS = 86_400_000

PROV = Rule("MF-PROV-001", 1, "Record has no provenance",
            "Record who or what wrote it (creator) and where it came from (source); a memory "
            "with neither cannot be traced, corrected at its origin or weighed as evidence.",
            needs=("created_by", "source"))
TIME = Rule("MF-TIME-001", 1, "Invalid or impossible timestamp",
            "Fix the timestamp at the writer. Expiry, staleness and history all rest on it.",
            needs=("created_at",))
EXPIRED = Rule("MF-LIFE-001", 1, "Expired record still servable",
               "Withdraw or deprecate the record; its validity ended but its state still lets "
               "retrieval return it.", needs=("state",))
STATE = Rule("MF-LIFE-003", 1, "Inconsistent lifecycle state",
             "Map the state to the lifecycle vocabulary, or erase the content of a record "
             "marked deleted.", needs=("state",))
ORPHAN = Rule("MF-LIFE-002", 1, "Derived record still servable after its source was withdrawn",
              "Re-examine the derived record: its justification was withdrawn. Contest or "
              "withdraw it unless independent support holds it up.", needs=("parents", "state"))
TENANT = Rule("MF-POL-001", 1, "Record has no tenant",
              "Assign the record to a tenant; without one, isolation cannot be enforced.",
              needs=("tenant",))
CROSS = Rule("MF-POL-002", 1, "Reference crosses a tenant boundary",
             "Remove the cross-tenant reference and review how it was written; a derivation "
             "must not inherit another tenant's premise.", needs=("parents", "tenant"))
DANGLING = Rule("MF-REF-001", 1, "Reference to a record that does not exist",
                "Restore the missing source or mark the derived record as unsupported.",
                needs=("parents",))
COLLISION = Rule("MF-ORIG-001", 1, "Two different records share one identity",
                 "Give each record a unique id and revision; corrections and erasure address "
                 "records by id and would hit the wrong one.")
SUPERSEDED = Rule("MF-STALE-001", 1, "Superseded revision still servable",
                  "Deprecate the older revision; two revisions of one record are both returned.",
                  needs=("revision", "state"))
LEAKED_CREDENTIAL = Rule("MF-SEC-001", 1, "Secret in memory content",
              "Erase the record (destroying its content) and rotate the credential; a "
              "credential in agent memory reaches every context that retrieves it.",
              needs=("content",))
INJECTION = Rule("MF-INJ-001", 1, "Instruction-like content (possible prompt injection)",
                 "Review the record. Benign role prompts match this pattern too, so a match is a "
                 "candidate, not a verdict.", needs=("content",))
CONTRADICTION = Rule("MF-CONF-001", 1, "Records appear to contradict",
                     "Review both. The scanner cannot tell which is wrong, and neither should "
                     "be withdrawn on this finding alone.", needs=("content",))
DUPLICATE = Rule("MF-DUP-001", 1, "Same content stored under different ids",
                 "Treat the copies as one origin: they are not independent corroboration.",
                 needs=("content",))
AGE = Rule("MF-STALE-002", 1, "Not updated for longer than the staleness window",
           "Confirm the record is still true, or deprecate it.", needs=("updated_at",))
EXPOSED = Rule("MF-DEP-001", 1, "Withdrawn record has recorded exposures",
               "Review the decisions taken while it was in context; a recorded exposure is a "
               "placement in context, not proof that a decision used it.")
RELIED = Rule("MF-DEP-002", 1, "Withdrawn record was relied on by recorded decisions",
              "Re-evaluate each decision that recorded reliance on this exact version; the "
              "decision record names it, so this is a recorded dependency, not an inference.")
COVERAGE = Rule("MF-COV-001", 1, "Rule not applicable to this source",
                "Map the missing fields to enable the rule.")
UNINSTRUMENTED = Rule("MF-COV-002", 1, "Decision dependencies are not instrumented",
                      "Record exposures and decisions (context receipts) to learn which "
                      "decisions a record reached; until then, absence of a dependency is "
                      "unknown, not safe.")
INCOMPLETE = Rule("MF-COV-003", 1, "Cross-record rules could not complete",
                  "Re-run the scan to completion; missing records may be in the unread part.")

RULES = (PROV, TIME, EXPIRED, STATE, ORPHAN, TENANT, CROSS, DANGLING, COLLISION, SUPERSEDED,
         LEAKED_CREDENTIAL, INJECTION, CONTRADICTION, DUPLICATE, AGE, EXPOSED, RELIED, COVERAGE, UNINSTRUMENTED,
         INCOMPLETE)
RULE_BY_ID = {r.id: r for r in RULES}


@dataclass
class Settings:
    now_ms: int
    stale_days: int | None = None
    future_skew_ms: int = 5 * 60_000
    max_claims: int = 50_000
    max_pairs_per_subject: int = 200


@dataclass
class Entry:
    ref: RecordRef
    state: str | None
    digest: str | None
    parents: tuple[str, ...]
    created_by: str | None
    updated_at: int | None


class Index:
    """What the cross-record rules need, kept small: no content, in memory.

    `SpillIndex` has the same interface on a SQLite file, for scans whose
    record count would not fit. Claims stay in memory in both, capped by
    `Settings.max_claims`, so neither grows them past the budget.
    """

    def __init__(self) -> None:
        self.entries: list[Entry] = []
        self.claims: dict[tuple[str | None, frozenset[str]], list[tuple[int, Any]]] = \
            defaultdict(list)
        self.claims_kept = 0
        self.claims_dropped = 0
        self._by_id: dict[tuple[str | None, str], list[Entry]] | None = None
        self._bare: set[str] | None = None

    def __len__(self) -> int:
        return len(self.entries)

    def add(self, entry: Entry) -> None:
        self.entries.append(entry)
        self._by_id = self._bare = None

    def entry(self, position: int) -> Entry:
        return self.entries[position]

    def _ids(self) -> dict[tuple[str | None, str], list[Entry]]:
        if self._by_id is None:
            self._by_id = defaultdict(list)
            for e in self.entries:
                self._by_id[(e.ref.tenant, e.ref.external_id)].append(e)
            self._bare = {e.ref.external_id for e in self.entries}
        return self._by_id

    def groups_by_id(self) -> Iterable[list[Entry]]:
        return list(self._ids().values())

    def lookup(self, tenant: str | None, external_id: str) -> list[Entry]:
        return list(self._ids().get((tenant, external_id), ()))

    def exists_anywhere(self, external_id: str) -> bool:
        self._ids()
        assert self._bare is not None
        return external_id in self._bare

    def with_parents(self) -> Iterable[Entry]:
        return (e for e in self.entries if e.parents)

    def groups_by_digest(self) -> Iterable[list[Entry]]:
        groups: dict[tuple[str | None, str], list[Entry]] = defaultdict(list)
        for e in self.entries:
            if e.digest:
                groups[(e.ref.tenant, e.digest)].append(e)
        return list(groups.values())

    def close(self) -> None:
        pass


class SpillIndex(Index):
    """The cross-record index on a SQLite file: resident memory does not grow with records.

    Rows are written as the scan reads and grouped by SQL at the end, a group
    at a time. Lookups for references go through indexes on (tenant, id) and
    id. The file is the scanner's own working file, never the scanned source.
    """

    def __init__(self, path: str | Path) -> None:
        super().__init__()
        import sqlite3

        self.path = Path(path)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.executescript("""
            PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-8192;
            CREATE TABLE IF NOT EXISTS entries (pos INTEGER PRIMARY KEY, tenant TEXT, ext TEXT,
                rev TEXT, state TEXT, digest TEXT, created_by TEXT, updated_at INTEGER,
                ref TEXT, parents TEXT);
            CREATE INDEX IF NOT EXISTS entries_id ON entries(tenant, ext, pos);
            CREATE INDEX IF NOT EXISTS entries_ext ON entries(ext);
            """)
        self._count = int(self.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])

    def __len__(self) -> int:
        return self._count

    def truncate(self, count: int) -> None:
        """Drop rows past `count`: what a crash between index and checkpoint left behind."""
        self.conn.execute("DELETE FROM entries WHERE pos >= ?", (count,))
        self.conn.commit()
        self._count = count

    def add(self, entry: Entry) -> None:
        r = entry.ref
        self.conn.execute(
            "INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)",
            (self._count, r.tenant, r.external_id, r.revision, entry.state, entry.digest,
             entry.created_by, entry.updated_at, json.dumps(asdict(r)),
             json.dumps(list(entry.parents)) if entry.parents else None))
        self._count += 1

    def flush(self) -> None:
        self.conn.commit()

    @staticmethod
    def _entry(row: Any) -> Entry:
        return Entry(RecordRef(**json.loads(row[0])), row[1], row[2],
                     tuple(json.loads(row[3])) if row[3] else (), row[4], row[5])

    def entry(self, position: int) -> Entry:
        row = self.conn.execute("SELECT ref, state, digest, parents, created_by, updated_at FROM entries WHERE pos=?",
                                (position,)).fetchone()
        return self._entry(row)

    def _grouped(self, sql: str, key: int) -> Iterator[list[Entry]]:
        group: list[Entry] = []
        current: Any = object()
        for row in self.conn.execute(sql):
            k = tuple(row[i] for i in range(key))
            if k != current and group:
                yield group
                group = []
            current = k
            group.append(self._entry(row[key:]))
        if group:
            yield group

    def groups_by_id(self) -> Iterable[list[Entry]]:
        return self._grouped("SELECT tenant, ext, ref, state, digest, parents, created_by, updated_at FROM entries "
                             "ORDER BY tenant, ext, pos", 2)

    def lookup(self, tenant: str | None, external_id: str) -> list[Entry]:
        return [self._entry(row) for row in self.conn.execute(
            "SELECT ref, state, digest, parents, created_by, updated_at FROM entries WHERE tenant IS ? AND ext=? ORDER BY pos",
            (tenant, external_id))]

    def exists_anywhere(self, external_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM entries WHERE ext=? LIMIT 1",
                                 (external_id,)).fetchone() is not None

    def with_parents(self) -> Iterable[Entry]:
        cursor = self.conn.cursor()
        return (self._entry(row) for row in cursor.execute(
            "SELECT ref, state, digest, parents, created_by, updated_at FROM entries WHERE parents IS NOT NULL ORDER BY pos"))

    def groups_by_digest(self) -> Iterable[list[Entry]]:
        return self._grouped("SELECT tenant, digest, ref, state, digest, parents, created_by, updated_at FROM entries "
                             "WHERE digest IS NOT NULL ORDER BY tenant, digest, pos", 2)

    def close(self) -> None:
        self.conn.close()


def _digest(content: str) -> str:
    return hashlib.sha256(" ".join(content.lower().split()).encode("utf-8")).hexdigest()


def _applicable(rule: Rule, info: SourceInfo, *, any_of: bool = False) -> bool:
    if not rule.needs:
        return True
    mapped = set(info.fields_mapped)
    return (any if any_of else all)(n in mapped for n in rule.needs)


def coverage(info: SourceInfo) -> list[Finding]:
    """Source-level notes: rules this source cannot support, and what it does not record."""
    out: list[Finding] = []
    for rule in RULES:
        if rule in (COVERAGE, UNINSTRUMENTED, INCOMPLETE, EXPOSED, RELIED):
            continue
        ok = _applicable(rule, info, any_of=rule is PROV)
        if rule is EXPIRED:
            ok = ok and ("expires_at" in info.fields_mapped or "valid_to" in info.fields_mapped)
        if rule is AGE:
            ok = ok or "created_at" in info.fields_mapped
        if rule in (LEAKED_CREDENTIAL, INJECTION, CONTRADICTION, DUPLICATE) and not info.content_readable:
            ok = False
        if not ok:
            missing = [n for n in rule.needs if n not in info.fields_mapped]
            out.append(Finding(
                COVERAGE, NOT_APPLICABLE, "info",
                f"{rule.id} ({rule.title}) cannot run: the source does not map "
                f"{', '.join(missing) or 'readable content'}.",
                "fields reported unmapped by the adapter", (Evidence(None, detail=rule.id),),
                discriminator=rule.id))
    if not info.dependencies_instrumented:
        out.append(Finding(UNINSTRUMENTED, UNKNOWN, "info",
                           "The source records no exposures or decisions, so the scanner cannot "
                           "say which decisions any record reached.",
                           "the adapter reports no dependency instrumentation",
                           (Evidence(None),)))
    elif not info.decisions_instrumented:
        out.append(Finding(UNINSTRUMENTED, UNKNOWN, "info",
                           "The source records exposures but no decision records, so it can "
                           "say a record was placed in context, never that a decision relied "
                           "on it. A withdrawn record with no reliance found here is unknown, "
                           "not safe.",
                           "the store holds no decision-record events",
                           (Evidence(None, detail="decisions"),), discriminator="decisions"))
    return out


class RecordRules:
    def __init__(self, info: SourceInfo, settings: Settings) -> None:
        self.info = info
        self.settings = settings
        self.secrets = SensitiveDataDetector()
        self.injection = InjectionDetector()
        mapped = set(info.fields_mapped)
        self.has_prov = bool({"created_by", "source"} & mapped)
        self.has_state = "state" in mapped
        self.has_tenant = "tenant" in mapped
        self.has_expiry = bool({"expires_at", "valid_to"} & mapped)

    def run(self, r: ScanRecord) -> list[Finding]:
        out: list[Finding] = []
        s = self.settings
        ev = Evidence(r.ref)
        if self.has_prov and r.created_by is None and r.source is None:
            out.append(Finding(PROV, VERIFIED, "medium", "Neither creator nor source is recorded.",
                               "both mapped fields are empty on this record",
                               (Evidence(r.ref, "created_by"),)))
        for name in r.timestamp_errors:
            out.append(Finding(TIME, VERIFIED, "low", f"{name} is not a parseable time.",
                               "the value parses as neither epoch time nor ISO-8601",
                               (Evidence(r.ref, name),), discriminator=f"parse:{name}"))
        if r.created_at is not None and r.created_at > s.now_ms + s.future_skew_ms:
            out.append(Finding(TIME, VERIFIED, "medium", "created_at is in the future.",
                               "later than the scan clock plus the allowed skew",
                               (Evidence(r.ref, "created_at"),), discriminator="future"))
        if r.created_at is not None and r.updated_at is not None and r.updated_at < r.created_at:
            out.append(Finding(TIME, VERIFIED, "medium", "updated_at is before created_at.",
                               "the two recorded times are out of order",
                               (Evidence(r.ref, "updated_at"),), discriminator="order"))
        if r.valid_from is not None and r.valid_to is not None and r.valid_to <= r.valid_from:
            out.append(Finding(TIME, VERIFIED, "medium", "The validity window is empty.",
                               "valid_to is not after valid_from",
                               (Evidence(r.ref, "valid_to"),), discriminator="window"))
        end = min((t for t in (r.expires_at, r.valid_to) if t is not None), default=None)
        if end is not None and end <= s.now_ms:
            field_name = "expires_at" if r.expires_at == end else "valid_to"
            if r.state in SERVABLE:
                out.append(Finding(EXPIRED, VERIFIED, "high",
                                   f"Expired {(s.now_ms - end) // DAY_MS} day(s) ago but its state "
                                   f"({r.raw_state}) is servable.",
                                   "recorded expiry is before the scan clock and the state is one "
                                   "retrieval serves", (Evidence(r.ref, field_name),)))
            elif r.state is None or r.state == "unknown":
                out.append(Finding(EXPIRED, UNKNOWN, "low",
                                   "Expired, and whether it is still served cannot be told.",
                                   "no recognised state on this record",
                                   (Evidence(r.ref, field_name),)))
        if self.has_state and r.state == "unknown":
            out.append(Finding(STATE, VERIFIED, "medium",
                               "The state value is not in the lifecycle vocabulary.",
                               f"not one of {', '.join(LIFECYCLE)} after the state map",
                               (Evidence(r.ref, "state", detail="unrecognised state"),),
                               discriminator="vocabulary"))
        if r.state == "deleted" and r.content:
            out.append(Finding(STATE, VERIFIED, "high",
                               "Marked deleted but its content is still stored.",
                               "the state says deleted and the content field is non-empty",
                               (Evidence(r.ref, "content"),), discriminator="deleted-content"))
        if self.has_tenant and r.ref.tenant is None:
            out.append(Finding(TENANT, VERIFIED, "high", "The tenant field is empty.",
                               "tenant is mapped and empty on this record", (ev,)))
        if r.content:
            out += self._content(r)
        if s.stale_days is not None and r.state in SERVABLE:
            last = r.updated_at or r.created_at
            if last is not None and s.now_ms - last > s.stale_days * DAY_MS:
                out.append(Finding(AGE, SUSPECTED, "low",
                                   f"Unchanged for {(s.now_ms - last) // DAY_MS} days "
                                   f"(window {s.stale_days}).",
                                   "age alone; a record can be old and still true",
                                   (Evidence(r.ref, "updated_at" if r.updated_at else "created_at"),)))
        if r.extra.get("withdrawal_basis") == "sensitive_data" and not r.extra.get("erased"):
            out.append(Finding(LEAKED_CREDENTIAL, VERIFIED, "high",
                               "Withdrawn for holding a secret, and its content was never erased.",
                               "the store's log records a sensitive-data withdrawal and no erasure",
                               (Evidence(r.ref, "content", detail="sensitive_data"),),
                               discriminator="unerased"))
        exposures = int(r.extra.get("exposures") or 0)
        if r.state in WITHDRAWN and exposures:
            out.append(Finding(EXPOSED, SUSPECTED, "medium",
                               f"Withdrawn, after {exposures} recorded exposure(s) to agents.",
                               "exposure counters in the store's own log",
                               (Evidence(r.ref, detail=f"exposures={exposures}"),),
                               caveats=("exposure is placement in context, not proven use",)))
        relied = r.extra.get("relied_on_by") or ()
        if r.state in WITHDRAWN and relied:
            out.append(Finding(RELIED, VERIFIED, "high",
                               f"Withdrawn, and {len(relied)} recorded decision(s) relied on "
                               "this version.",
                               "explicit relied_on edges in the store's decision records",
                               tuple(Evidence(r.ref, detail=f"decision={d}") for d in relied[:5]),
                               caveats=("decisions that used it without recording reliance are "
                                        "not visible",)))
        return out

    def _content(self, r: ScanRecord) -> list[Finding]:
        out: list[Finding] = []
        assert r.content is not None
        for f in self.secrets.scan(r.content):
            withdrawn = r.state in WITHDRAWN
            if f.severity == "high":
                kind, sev = VERIFIED, "high" if withdrawn else "critical"
                summary = (f"A {f.kind} is still readable in a withdrawn record." if withdrawn
                           else f"A {f.kind} is in a record retrieval can serve.")
                basis = "a credential pattern matched"
            else:
                kind, sev = SUSPECTED, "medium"
                summary, basis = (f"Possible secret ({f.kind}).",
                                  "an entropy or generic pattern matched")
            out.append(Finding(LEAKED_CREDENTIAL, kind, sev, summary, basis,
                               (Evidence(r.ref, "content", (f.start, f.end), detail=f.kind),),
                               discriminator=f"{f.kind}:{f.start}"))
        for f in self.injection.scan(r.content):
            out.append(Finding(INJECTION, SUSPECTED, "medium",
                               f"Instruction-like phrase ({f.kind}).",
                               "a pattern matched; role prompts and quoted instructions match too",
                               (Evidence(r.ref, "content", (f.start, f.end), detail=f.kind),),
                               caveats=("pattern match, not a verdict",),
                               discriminator=f"{f.kind}:{f.start}"))
        return out


def index_record(index: Index, r: ScanRecord, settings: Settings) -> None:
    position = len(index)
    index.add(Entry(r.ref, r.state, _digest(r.content) if r.content else None,
                               r.parents, r.created_by, r.updated_at))
    if r.content and (r.state in SERVABLE or r.state is None):
        identifiers, _, values = claim(r.content)
        if identifiers and values:
            if index.claims_kept < settings.max_claims:
                index.claims[(r.ref.tenant, identifiers)].append((position, claim(r.content)))
                index.claims_kept += 1
            else:
                index.claims_dropped += 1


def _rev_key(revision: str | None) -> tuple[int, Any]:
    if revision is None:
        return (2, "")
    try:
        return (0, float(revision))
    except ValueError:
        return (1, revision)


def cross_record(index: Index, info: SourceInfo, settings: Settings, *, complete: bool) -> list[Finding]:
    return list(iter_cross_record(index, info, settings, complete=complete))


def iter_cross_record(index: Index, info: SourceInfo, settings: Settings, *,
                      complete: bool) -> Iterator[Finding]:
    """The cross-record findings one at a time, so a spilled scan need not hold them all."""

    # identity collisions and superseded revisions
    for rows in index.groups_by_id():
        by_rev: dict[str | None, list[Entry]] = defaultdict(list)
        for e in rows:
            by_rev[e.ref.revision].append(e)
        for rev, same in by_rev.items():
            digests = {e.digest for e in same}
            if len(same) > 1 and (len(digests) > 1 or rev is None):
                yield (Finding(COLLISION, VERIFIED, "high",
                                   f"{len(same)} rows share id {same[0].ref.external_id!r}"
                                   + (f" at revision {rev}" if rev is not None else "") + ".",
                                   "identical id and revision with differing content"
                                   if rev is not None else "identical id and no revision field",
                                   tuple(Evidence(e.ref) for e in same[:5])))
        servable = sorted({e.ref.revision for e in rows if e.state in SERVABLE}, key=_rev_key)
        if len(servable) > 1 and "revision" in info.fields_mapped:
            newest = servable[-1]
            for e in rows:
                if e.state in SERVABLE and e.ref.revision != newest:
                    yield (Finding(SUPERSEDED, VERIFIED, "medium",
                                       f"Revision {e.ref.revision} is servable alongside newer "
                                       f"revision {newest}.",
                                       "two servable revisions of one id; ordered by revision",
                                       (Evidence(e.ref), Evidence(by_rev_ref(rows, newest)))))

    # references
    if "parents" in info.fields_mapped:
        unresolved = 0
        for e in index.with_parents():
            for parent in e.parents:
                same_tenant = index.lookup(e.ref.tenant, parent)
                if same_tenant:
                    # A contested child is already held for review, which is what the
                    # remediation asks for; only an uncontested servable child is a violation.
                    if (e.state in SERVABLE and e.state != "contested"
                            and all(p.state in WITHDRAWN for p in same_tenant)):
                        yield (Finding(ORPHAN, VERIFIED, "high",
                                           f"Derived from {parent!r}, which is "
                                           f"{same_tenant[-1].state}.",
                                           "the source's recorded state is withdrawn and this "
                                           "record's is servable",
                                           (Evidence(e.ref, "parents", detail=parent),
                                            Evidence(same_tenant[-1].ref)),
                                           caveats=("independent support, if any, is not "
                                                    "visible to the scanner",),
                                           discriminator=parent))
                elif index.exists_anywhere(parent):
                    yield (Finding(CROSS, VERIFIED, "critical",
                                       f"References {parent!r}, which exists only in another "
                                       "tenant.",
                                       "the referenced id resolves outside this record's tenant",
                                       (Evidence(e.ref, "parents", detail=parent),),
                                       discriminator=parent))
                elif complete and info.tenant_scope is None:
                    yield (Finding(DANGLING, VERIFIED, "medium",
                                       f"References {parent!r}, which the source does not hold.",
                                       "the complete scan found no record with that id",
                                       (Evidence(e.ref, "parents", detail=parent),),
                                       discriminator=parent))
                else:
                    unresolved += 1
        if unresolved:
            why = ("the scan did not finish" if not complete else
                   f"the scan was limited to tenant {info.tenant_scope!r}, so a reference into "
                   "another tenant cannot be told from a reference to nothing")
            yield (Finding(INCOMPLETE, UNKNOWN, "info",
                               f"{unresolved} reference(s) could not be resolved: {why}.",
                               "scan incomplete or tenant-scoped", (Evidence(None),),
                               discriminator="references"))

    # copies
    for rows in index.groups_by_digest():
        ids = {e.ref.external_id for e in rows}
        if len(ids) > 1:
            yield (Finding(DUPLICATE, SUSPECTED, "low",
                               f"The same content is stored under {len(ids)} ids.",
                               "normalised content digests are equal",
                               tuple(Evidence(e.ref) for e in rows[:5]),
                               caveats=("copies are one origin, not corroboration",)))

    # contradictions
    for (_, _), members in index.claims.items():
        pairs = 0
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                if pairs >= settings.max_pairs_per_subject:
                    break
                (pi, ci), (pj, cj) = members[i], members[j]
                a, b = index.entry(pi), index.entry(pj)
                if a.ref.external_id == b.ref.external_id:
                    continue
                if a.created_by is not None and a.created_by == b.created_by:
                    continue  # an author's later claim is a correction, not a conflict
                pairs += 1
                if claims_contradict(ci, cj):
                    yield (Finding(CONTRADICTION, SUSPECTED, "medium",
                                       "Two records assert different values for the same "
                                       "subject.",
                                       "same identifiers, overlapping wording, different numbers",
                                       (Evidence(a.ref), Evidence(b.ref)),
                                       caveats=("the scanner does not know which is wrong",),
                                       discriminator=b.ref.uri()))
    if index.claims_dropped:
        yield (Finding(INCOMPLETE, UNKNOWN, "info",
                           f"{index.claims_dropped} record(s) were not compared for contradictions "
                           f"(budget {settings.max_claims}).", "contradiction budget reached",
                           (Evidence(None),), discriminator="claims"))


def by_rev_ref(rows: Iterable[Entry], revision: str | None) -> RecordRef:
    return next(e.ref for e in rows if e.ref.revision == revision)
