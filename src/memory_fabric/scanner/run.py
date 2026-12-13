"""Run a scan: page through a source, apply the rules, and say how complete the answer is.

    from memory_fabric.scanner import open_adapter, scan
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
- **Bounded.** Memory grows with the record count only through the compact
  index. Contradiction claims are capped (`Settings.max_claims`).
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
from .detectors import (RULE_BY_ID, RULES, Entry, Index, RecordRules, Settings, coverage, cross_record,
                        index_record)
from .findings import Finding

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

    def to_json(self) -> dict[str, Any]:
        counts: dict[str, dict[str, int]] = {}
        for f in self.findings:
            counts.setdefault(f["kind"], {}).setdefault(f["severity"], 0)
            counts[f["kind"]][f["severity"]] += 1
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
         sleep: Callable[[float], None] = time.sleep,
         clock: Callable[[], float] = time.monotonic) -> ScanReport:
    """Scan `adapter`'s source; see the module docstring for the guarantees."""
    settings = Settings(now_ms=int(time.time() * 1000) if now_ms is None else now_ms,
                        stale_days=stale_days)
    info = adapter.info()
    before = adapter.fingerprint()
    rules = RecordRules(info, settings)
    index = Index()
    per_record: dict[str, list[dict[str, Any]]] = {}
    digests: dict[str, list[str]] = {}
    malformed: list[str] = []
    cursor: str | None = None
    records_read = pages = reused = 0
    cp_path = Path(checkpoint) if checkpoint else None
    mapping = getattr(adapter, "mapping", None)
    implicit = mapping is not None and not getattr(mapping, "explicit", True)
    seen_fields: set[str] = set()

    if cp_path and cp_path.exists():
        saved = json.loads(cp_path.read_text(encoding="utf-8"))
        if saved.get("schema") != CHECKPOINT_SCHEMA:
            raise SourceError(f"{cp_path} is not a scan checkpoint")
        if saved["fingerprint"] != before:
            raise SourceError("the source changed since the checkpoint was taken; "
                              "delete the checkpoint to scan from the start")
        cursor = saved["cursor"]
        records_read, pages = saved["records_read"], saved["pages"]
        per_record, digests, malformed = saved["per_record"], saved["digests"], saved["malformed"]
        seen_fields = set(saved.get("seen_fields", []))
        for d in saved["entries"]:
            index.entries.append(_entry_from(d))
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
            malformed += page.malformed
            for record in page.records:
                records_read += 1
                seen_fields |= record.present
                uri = record.ref.uri()
                digest = _record_digest(record)
                key = f"{uri}#{digest}"
                if digest in (prior.get(uri) or ()):
                    per_record[key] = prior_findings.get(key, [])
                    reused += 1
                else:
                    per_record[key] = [f.to_json() for f in rules.run(record)]
                digests.setdefault(uri, []).append(digest)
                index_record(index, record, settings)
            if rate_per_s:
                rate_count += len(page.records)
                wait = rate_count / rate_per_s - (clock() - rate_started)
                if wait > 0:
                    sleep(wait)
            cursor = page.next_cursor
            if cp_path:
                _save_checkpoint(cp_path, before, cursor, records_read, pages, per_record,
                                 digests, malformed, index, seen_fields)
            if cursor is None:
                break
    except SourceError as exc:
        status, reason = "failed", str(exc)
    after = adapter.fingerprint()
    if after != before:
        status = "failed"
        reason = ("the source changed during the scan (fingerprint "
                  f"{before[:24]} → {after[:24]}); results do not describe one state")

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
    findings: list[Finding] = coverage(info)
    findings += cross_record(index, info, settings, complete=complete)
    out = [f.to_json() for f in findings]
    for items in per_record.values():
        out += items
    per_record_index = {k: [f["id"] for f in v] for k, v in per_record.items() if v}
    seen: set[str] = set()
    unique = []
    for f in out:
        if f["id"] not in seen:
            seen.add(f["id"])
            unique.append(f)
    unique.sort(key=lambda f: (["critical", "high", "medium", "low", "info"].index(f["severity"]),
                               f["rule"], f["id"]))
    if cp_path and complete and cp_path.exists():
        cp_path.unlink()
    source = info.to_json()
    source["fingerprint_before"], source["fingerprint_after"] = before, after
    return ScanReport(
        source=source,
        completeness={"status": status, "reason": reason, "records_read": records_read,
                      "pages": pages, "malformed": len(malformed),
                      "malformed_rows": malformed[:100], "reused_from_previous": reused,
                      "claims_compared": index.claims_kept, "claims_skipped": index.claims_dropped,
                      "cursor": cursor if not complete else None},
        findings=unique,
        settings={"now_ms": settings.now_ms, "stale_days": stale_days, "page_size": page_size,
                  "max_records": max_records, "rate_per_s": rate_per_s, "deadline_s": deadline_s},
        record_digests=digests, per_record_findings=per_record_index)


def _save_checkpoint(path: Path, fingerprint: str, cursor: str | None, records_read: int,
                     pages: int, per_record: dict[str, Any], digests: dict[str, list[str]],
                     malformed: list[str], index: Index, seen_fields: set[str]) -> None:
    data = {"schema": CHECKPOINT_SCHEMA, "fingerprint": fingerprint, "cursor": cursor,
            "records_read": records_read, "pages": pages, "per_record": per_record,
            "digests": digests, "malformed": malformed,
            "entries": [_entry_json(e) for e in index.entries],
            "claims_kept": index.claims_kept, "claims_dropped": index.claims_dropped,
            "seen_fields": sorted(seen_fields)}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)
