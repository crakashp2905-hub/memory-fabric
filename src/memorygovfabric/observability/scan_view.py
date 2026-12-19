"""The Control Center's view of a memory health scan: filters and drill-down, read-only.

The dashboard reads a scan report (`memorygovfabric scan --report scan.json`) and,
if given, the triage file kept with it. It never runs a scan and never changes
triage: each finding shows the command that would.

Reports are content-free by construction, but the dashboard may be pointed at
any JSON file. Every finding is therefore projected onto an allowlist of fields
before it is served. A field the allowlist does not name (memory text, say,
in a hand-edited report) does not reach the page.
"""

from __future__ import annotations

__stability__ = "experimental"

import json
from pathlib import Path
from typing import Any

SEVERITIES = ("critical", "high", "medium", "low", "info")
_FINDING_KEYS = ("id", "rule", "rule_version", "title", "kind", "severity", "summary",
                 "confidence_basis", "remediation", "caveats", "scope")
_RECORD_KEYS = ("uri", "provider", "instance", "namespace", "tenant", "external_id",
                "revision")
_EVIDENCE_KEYS = ("field", "span", "detail")
_SOURCE_KEYS = ("provider", "instance", "snapshot", "consistent_snapshot",
                "tenant_filtered_at_source", "tenant_scope", "dependencies_instrumented",
                "decisions_instrumented", "content_readable", "fields_mapped", "fields_missing",
                "notes")
_COMPLETENESS_KEYS = ("status", "reason", "records_read", "pages", "malformed",
                      "claims_compared", "claims_skipped", "spilled", "findings_total",
                      "findings_in_report")


class ScanViewError(ValueError):
    """The report or triage file cannot be read as one."""


def _load(path: str | Path, what: str) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScanViewError(f"{what} unreadable: {type(exc).__name__}") from None
    if not isinstance(data, dict):
        raise ScanViewError(f"{what} is not a JSON object")
    return data


def _pick(d: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: d[k] for k in keys if isinstance(d, dict) and k in d}


def _evidence(e: Any) -> dict[str, Any]:
    out = _pick(e, _EVIDENCE_KEYS)
    record = e.get("record") if isinstance(e, dict) else None
    out["record"] = _pick(record, _RECORD_KEYS) if record else None
    return out


def _finding(f: dict[str, Any], triage: dict[str, Any]) -> dict[str, Any]:
    out = _pick(f, _FINDING_KEYS)
    out["evidence"] = [_evidence(e) for e in f.get("evidence") or []]
    state = triage.get(str(f.get("id")), {})
    out["triage"] = {"status": state.get("status", (f.get("triage") or {}).get("status", "open")),
                     "suppressed_until": state.get("suppressed_until")}
    return out


def _record_uri(f: dict[str, Any]) -> str | None:
    for e in f.get("evidence") or []:
        record = e.get("record") if isinstance(e, dict) else None
        if record and record.get("uri"):
            return str(record["uri"])
    return None


def load(report_path: str | Path, triage_path: str | Path | None = None
         ) -> tuple[dict[str, Any], dict[str, Any]]:
    report = _load(report_path, "scan report")
    if not isinstance(report.get("findings"), list):
        raise ScanViewError("scan report has no findings list")
    triage: dict[str, Any] = {}
    if triage_path and Path(triage_path).exists():
        triage = _load(triage_path, "triage file").get("findings") or {}
    return report, triage


def summary(report_path: str | Path, triage_path: str | Path | None = None, *,
            rule: str | None = None, severity: str | None = None, kind: str | None = None,
            status: str | None = None, offset: int = 0, limit: int = 100) -> dict[str, Any]:
    """The report's headline, its facets, and one filtered page of findings."""
    report, triage = load(report_path, triage_path)
    findings = [_finding(f, triage) for f in report["findings"] if isinstance(f, dict)]
    facets: dict[str, dict[str, int]] = {"rule": {}, "severity": {}, "kind": {}, "status": {}}
    for f in findings:
        for facet, value in (("rule", f.get("rule")), ("severity", f.get("severity")),
                             ("kind", f.get("kind")), ("status", f["triage"]["status"])):
            facets[facet][str(value)] = facets[facet].get(str(value), 0) + 1
    chosen = [f for f in findings
              if (rule is None or f.get("rule") == rule)
              and (severity is None or f.get("severity") == severity)
              and (kind is None or f.get("kind") == kind)
              and (status is None or f["triage"]["status"] == status)]
    completeness = _pick(report.get("completeness"), _COMPLETENESS_KEYS)
    truncated = (isinstance(completeness.get("findings_total"), int)
                 and completeness["findings_total"] > len(findings))
    return {"source": _pick(report.get("source"), _SOURCE_KEYS),
            "completeness": completeness, "counts": report.get("counts") or {},
            "facets": facets, "total": len(chosen), "offset": offset,
            "findings": chosen[offset:offset + limit],
            "truncated": truncated,
            "caveat": ("This report holds only the most severe findings of a spilled scan; "
                       "counts cover all of them." if truncated else None)}


def finding(report_path: str | Path, finding_id: str,
            triage_path: str | Path | None = None) -> dict[str, Any]:
    """One finding in full, its triage history, and the other findings on the same record."""
    report, triage = load(report_path, triage_path)
    raw = next((f for f in report["findings"] if isinstance(f, dict) and f.get("id") == finding_id),
               None)
    if raw is None:
        raise KeyError(finding_id)
    uri = _record_uri(raw)
    related = [_finding(f, triage) for f in report["findings"]
               if isinstance(f, dict) and f.get("id") != finding_id and uri is not None
               and _record_uri(f) == uri]
    history = [_pick(h, ("at", "event", "from", "to", "by", "note", "expires_ms"))
               for h in (triage.get(finding_id, {}).get("history") or [])]
    return {"finding": _finding(raw, triage), "record": uri, "related": related,
            "history": history,
            "actions": [f"memorygovfabric scan-triage TRIAGE.json {finding_id} --status "
                        f"{s} --by YOU --note '...'"
                        for s in ("acknowledged", "false_positive", "fixed")]}
