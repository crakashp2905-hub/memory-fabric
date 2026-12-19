"""Run a scan: page through a source, apply the rules, and say how complete the answer is.

    from memorygovfabric.scanner import open_adapter, scan
    report = scan(open_adapter("jsonl", "memories.jsonl"))
    report.completeness["status"]      # complete | partial | cancelled | failed

Properties a caller can rely on:

- **Read-only.** The adapter cannot write, and the scanner checks
  `fingerprint()` before and after. A change fails the scan (`failed`, with
  the reason), so a scan never reports results against a source that moved
  under it as though it had not.
- **Resumable.** With `checkpoint=path`, state is saved after every page,
  including the cursor, the compact cross-record index and the per-record
  findings. A later call with the same path continues where it stopped. A
  checkpoint taken against a different source fingerprint is refused, not
  silently mixed.
- **Incremental.** With `previous=` a prior report's record digests, records
  whose revision and content digest are unchanged reuse their earlier
  per-record findings. Cross-record rules always run fresh.
- **Bounded.** By default memory grows with the record count through the
  compact index and the per-record digests kept for incremental rescans. With
  `spill=<directory>` the index and the per-record findings go to a SQLite
  working file there instead, and resident memory no longer grows with the
  record count: it grows with the findings reported, and with the claims,
  which are capped (`Settings.max_claims`) in both modes. A spilled scan
  keeps no record digests, so it cannot feed a later `previous=` rescan.
  Malformed rows are counted and only the first 100 positions kept.
  `max_records`, `rate_per_s` and `deadline_s` bound work, and `cancel` (a
  `threading.Event`) stops at the next page.
"""

from __future__ import annotations

__stability__ = "beta"

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .contract import SCAN_CONTRACT, ReadAdapter, RecordRef, SourceError
from .detectors import (RULE_BY_ID, RULES, Entry, Index, RecordRules, Settings, SpillIndex, coverage,
                        cross_record, index_record, iter_cross_record)

MALFORMED_KEPT = 100
SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"]
REPORT_SCHEMA = "memory-fabric.scan-report.v1"
CHECKPOINT_SCHEMA = "memory-fabric.scan-checkpoint.v1"


@dataclass
class ScanReport:
    source: dict[str, Any]
    completeness: dict[str, Any]
    findings: list[dict[str, Any]]
    settings: dict[str, Any]
    record_digests: dict[str, list[str]] = field(default_factory=dict)
    """Record uri → digests of what the per-record rules saw, for incremental rescans.
    A list, because two rows can share an id and revision (that is MF-ORIG-001)."""

    per_record_findings: dict[str, list[str]] = field(default_factory=dict)
    """`uri#digest` → ids of the per-record findings it produced (for reuse)."""

    counts: dict[str, dict[str, int]] | None = None
    """Kind → severity → count over every finding. Set by a spilled scan, whose
    `findings` holds only the first `report_findings` of them."""

    def to_json(self) -> dict[str, Any]:
        counts: dict[str, dict[str, int]] = {}
        for f in self.findings:
            counts.setdefault(f["kind"], {}).setdefault(f["severity"], 0)
            counts[f["kind"]][f["severity"]] += 1
        if self.counts is not None:
            counts = self.counts
        return {"schema": REPORT_SCHEMA, "contract": SCAN_CONTRACT, "source": self.source,
                "completeness": self.completeness, "settings": self.settings,
                "rules": [{"id": r.id, "version": r.version, "title": r.title} for r in RULES],
                "counts": counts, "findings": self.findings,
                "record_digests": self.record_digests,
                "per_record_findings": self.per_record_findings}


def _record_digest(record: Any) -> str:
    raw = json.dumps([record.ref.uri(), record.content, record.created_by, record.source,
                      record.raw_state, record.created_at, record.updated_at, record.valid_from,
                      record.valid_to, record.expires_at, list(record.parents),
                      sorted(record.present), list(record.timestamp_errors),
                      dict(record.extra)], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _entry_json(e: Entry) -> dict[str, Any]:
    return {"ref": asdict(e.ref), "state": e.state, "digest": e.digest,
            "parents": list(e.parents), "created_by": e.created_by, "updated_at": e.updated_at}


def _entry_from(d: dict[str, Any]) -> Entry:
    return Entry(RecordRef(**d["ref"]), d["state"], d["digest"], tuple(d["parents"]),
                 d["created_by"], d["updated_at"])


def scan(adapter: ReadAdapter, *, now_ms: int | None = None, stale_days: int | None = None,
         page_size: int = 500, max_records: int | None = None, rate_per_s: float | None = None,
         deadline_s: float | None = None, cancel: threading.Event | None = None,
         checkpoint: str | Path | None = None, previous: dict[str, Any] | None = None,
         spill: str | Path | None = None, report_findings: int = 10_000,
         sleep: Callable[[float], None] = time.sleep,
         clock: Callable[[], float] = time.monotonic) -> ScanReport:
    """Scan `adapter`'s source; see the module docstring for the guarantees."""
    settings = Settings(now_ms=int(time.time() * 1000) if now_ms is None else now_ms,
                        stale_days=stale_days)
    info = adapter.info()
    before = adapter.fingerprint()
    rules = RecordRules(info, settings)
    cp_path = Path(checkpoint) if checkpoint else None
    if spill is not None and previous is not None:
        raise ValueError("previous= reuses record digests, which a spilled scan does not keep")
    index: Index
    spill_path: Path | None = None
    if spill is not None:
        Path(spill).mkdir(parents=True, exist_ok=True)
        name = (hashlib.sha256(str(cp_path.resolve()).encode()).hexdigest()[:16]
                if cp_path else f"{time.time_ns()}-{threading.get_ident()}")
        spill_path = Path(spill) / f"scan-index-{name}.sqlite"
        if not (cp_path and cp_path.exists()) and spill_path.exists():
            spill_path.unlink()
        index = SpillIndex(spill_path)
        index.conn.execute("CREATE TABLE IF NOT EXISTS findings (pos INTEGER, key TEXT, "
                           "body TEXT)")
    else:
        index = Index()
    per_record: dict[str, list[dict[str, Any]]] = {}
    digests: dict[str, list[str]] = {}
    malformed: list[str] = []
    malformed_count = 0
    cursor: str | None = None
    records_read = pages = reused = 0
    mapping = getattr(adapter, "mapping", None)
    implicit = mapping is not None and not getattr(mapping, "explicit", True)
    seen_fields: set[str] = set()

    if cp_path and cp_path.exists():
        saved = json.loads(cp_path.read_text(encoding="utf-8"))
        if saved.get("schema") != CHECKPOINT_SCHEMA:
            raise SourceError(f"{cp_path} is not a scan checkpoint")
        if saved["fingerprint"] != before:
            index.close()
            raise SourceError("the source changed since the checkpoint was taken; "
                              "delete the checkpoint to scan from the start")
        if bool(saved.get("spilled")) != (spill is not None):
            index.close()
            raise SourceError("the checkpoint was taken with" + ("out" if spill else "")
                              + " --spill; resume it the same way")
        cursor = saved["cursor"]
        records_read, pages = saved["records_read"], saved["pages"]
        malformed = saved["malformed"]
        malformed_count = saved.get("malformed_count", len(malformed))
        seen_fields = set(saved.get("seen_fields", []))
        if isinstance(index, SpillIndex):
            # Rows written after the last checkpoint belong to a page that will be read again.
            index.truncate(records_read)
            index.conn.execute("DELETE FROM findings WHERE pos >= ?", (records_read,))
        else:
            per_record, digests = saved["per_record"], saved["digests"]
            for d in saved["entries"]:
                index.add(_entry_from(d))
        # Claims are not checkpointed (they are derived from content); the
        # contradiction rule on a resumed scan covers only records read after it.
        index.claims_dropped += saved.get("claims_kept", 0) + saved.get("claims_dropped", 0)

    prior = (previous or {}).get("record_digests") or {}
    prior_findings: dict[str, list[dict[str, Any]]] = {}
    prior_by_id = {f["id"]: f for f in (previous or {}).get("findings", [])}
    for key, ids in ((previous or {}).get("per_record_findings") or {}).items():
        prior_findings[key] = [prior_by_id[i] for i in ids if i in prior_by_id]

    status, reason = "complete", None
    started = clock()
    rate_started, rate_count = clock(), 0
    try:
        while True:
            if cancel is not None and cancel.is_set():
                status, reason = "cancelled", "cancelled by the caller"
                break
            if deadline_s is not None and clock() - started > deadline_s:
                status, reason = "partial", f"deadline of {deadline_s}s reached"
                break
            if max_records is not None and records_read >= max_records:
                status, reason = "partial", f"max_records={max_records} reached"
                break
            limit = page_size if max_records is None else min(page_size, max_records - records_read)
            page = adapter.page(cursor, limit)
            pages += 1
            malformed_count += len(page.malformed)
            malformed += page.malformed[:max(0, MALFORMED_KEPT - len(malformed))]
            for record in page.records:
                seen_fields |= record.present
                uri = record.ref.uri()
                digest = _record_digest(record)
                key = f"{uri}#{digest}"
                if isinstance(index, SpillIndex):
                    found = [f.to_json() for f in rules.run(record)]
                    if found:
                        index.conn.execute("INSERT INTO findings VALUES (?,?,?)",
                                           (records_read, key, json.dumps(found)))
                elif digest in (prior.get(uri) or ()):
                    per_record[key] = prior_findings.get(key, [])
                    reused += 1
                else:
                    per_record[key] = [f.to_json() for f in rules.run(record)]
                if not isinstance(index, SpillIndex):
                    digests.setdefault(uri, []).append(digest)
                index_record(index, record, settings)
                records_read += 1
            if isinstance(index, SpillIndex):
                index.flush()
            if rate_per_s:
                rate_count += len(page.records)
                wait = rate_count / rate_per_s - (clock() - rate_started)
                if wait > 0:
                    sleep(wait)
            cursor = page.next_cursor
            if cp_path:
                _save_checkpoint(cp_path, before, cursor, records_read, pages, per_record,
                                 digests, malformed, malformed_count, index, seen_fields)
            if cursor is None:
                break
    except SourceError as exc:
        status, reason = "failed", str(exc)
    after = adapter.fingerprint()
    if after != before:
        status = "failed"
        reason = ("the source changed during the scan (fingerprint "
                  f"{before[:24]} → {after[:24]}); results do not describe one state")

    if status == "complete" and records_read == 0 and malformed_count:
        # Every row was rejected, so nothing was checked. Reporting that as a
        # clean, complete scan would tell an operator their store is healthy
        # when the scanner has not read it - usually a missing --mapping.
        first = malformed[0] if malformed else "no detail kept"
        status, reason = "failed", (
            f"no record could be read: all {malformed_count} row(s) were rejected "
            f"(first: {first}); if the export names its fields differently, "
            "pass --mapping")
    complete = status == "complete"
    if implicit:
        # No mapping was given, so "mapped" means "some record carries it".
        info.fields_mapped = tuple(f for f in info.fields_mapped
                                   if f in seen_fields or f == "external_id")
        info.notes.append("no mapping given: a field counts as mapped only where some record "
                          "carries it")
        mapped = set(info.fields_mapped)

        def applies(rule_id: str) -> bool:
            rule = RULE_BY_ID[rule_id]
            if not rule.needs:
                return True
            if rule_id == "MF-PROV-001":
                return any(n in mapped for n in rule.needs)
            return all(n in mapped for n in rule.needs)

        per_record = {k: [f for f in v if applies(f["rule"])] for k, v in per_record.items()}
    else:
        def applies(rule_id: str) -> bool:
            return True
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    counts: dict[str, dict[str, int]] | None = None
    findings_file: Path | None = None
    total = 0

    if isinstance(index, SpillIndex):
        # Every finding goes to the working file, deduplicated by id; the report keeps
        # the most severe `report_findings` and exact counts, and the full ordered
        # list is written next to the working file.
        conn = index.conn
        conn.execute("DROP TABLE IF EXISTS final")
        conn.execute("CREATE TABLE final (id TEXT PRIMARY KEY, rank INTEGER, rule TEXT, "
                     "kind TEXT, severity TEXT, body TEXT)")

        def put(f: dict[str, Any]) -> None:
            if applies(f["rule"]):
                conn.execute("INSERT OR IGNORE INTO final VALUES (?,?,?,?,?,?)",
                             (f["id"], SEVERITY_ORDER.index(f["severity"]), f["rule"],
                              f["kind"], f["severity"], json.dumps(f)))

        for finding in coverage(info):
            put(finding.to_json())
        for finding in iter_cross_record(index, info, settings, complete=complete):
            put(finding.to_json())
        for (body,) in conn.cursor().execute("SELECT body FROM findings ORDER BY pos"):
            for f in json.loads(body):
                put(f)
        conn.commit()
        counts = {}
        for kind, severity, n in conn.execute(
                "SELECT kind, severity, COUNT(*) FROM final GROUP BY kind, severity"):
            counts.setdefault(kind, {})[severity] = n
            total += n
        ordered = "SELECT body FROM final ORDER BY rank, rule, id"
        unique = [json.loads(b) for (b,) in conn.execute(ordered + " LIMIT ?",
                                                         (report_findings,))]
        assert spill_path is not None
        findings_file = spill_path.with_name(spill_path.stem.replace("scan-index", "findings")
                                             + ".jsonl")
        with findings_file.open("w", encoding="utf-8") as handle:
            for (b,) in conn.execute(ordered):
                handle.write(b + "\n")
        if implicit:
            info.notes.append("spilled scan: per-record findings for unmapped fields dropped "
                              "at the end, as in memory")
        info.notes.append("spilled scan: the cross-record index and the findings were kept "
                          "on disk; no record digests are kept for a later incremental rescan")
    else:
        def keep(items: list[dict[str, Any]]) -> None:
            for f in items:
                if f["id"] not in seen and applies(f["rule"]):
                    seen.add(f["id"])
                    unique.append(f)

        keep([f.to_json() for f in coverage(info)])
        keep([f.to_json() for f in cross_record(index, info, settings, complete=complete)])
        for items in per_record.values():
            keep(items)
        unique.sort(key=lambda f: (SEVERITY_ORDER.index(f["severity"]), f["rule"], f["id"]))
        total = len(unique)
    per_record_index = {k: [f["id"] for f in v] for k, v in per_record.items() if v}
    claims_kept, claims_dropped = index.claims_kept, index.claims_dropped
    index.close()
    if spill_path is not None and (complete or cp_path is None) and spill_path.exists():
        spill_path.unlink()
    if cp_path and complete and cp_path.exists():
        cp_path.unlink()
    source = info.to_json()
    source["fingerprint_before"], source["fingerprint_after"] = before, after
    return ScanReport(
        source=source,
        completeness={"status": status, "reason": reason, "records_read": records_read,
                      "pages": pages, "malformed": malformed_count,
                      "malformed_rows": malformed[:MALFORMED_KEPT], "reused_from_previous": reused,
                      "claims_compared": claims_kept, "claims_skipped": claims_dropped,
                      "spilled": spill is not None, "findings_total": total,
                      "findings_in_report": len(unique),
                      "findings_file": str(findings_file) if findings_file else None,
                      "cursor": cursor if not complete else None},
        findings=unique,
        settings={"now_ms": settings.now_ms, "stale_days": stale_days, "page_size": page_size,
                  "max_records": max_records, "rate_per_s": rate_per_s, "deadline_s": deadline_s},
        record_digests=digests, per_record_findings=per_record_index, counts=counts)


def _save_checkpoint(path: Path, fingerprint: str, cursor: str | None, records_read: int,
                     pages: int, per_record: dict[str, Any], digests: dict[str, list[str]],
                     malformed: list[str], malformed_count: int, index: Index,
                     seen_fields: set[str]) -> None:
    spilled = isinstance(index, SpillIndex)
    data = {"schema": CHECKPOINT_SCHEMA, "fingerprint": fingerprint, "cursor": cursor,
            "records_read": records_read, "pages": pages,
            "per_record": {} if spilled else per_record, "digests": {} if spilled else digests,
            "malformed": malformed, "malformed_count": malformed_count, "spilled": spilled,
            "entries": [] if spilled else [_entry_json(e) for e in index.entries],
            "claims_kept": index.claims_kept, "claims_dropped": index.claims_dropped,
            "seen_fields": sorted(seen_fields)}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)
