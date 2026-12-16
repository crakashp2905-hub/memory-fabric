"""Triage state for findings across scans: status, notes, suppression with expiry, history.

The state lives in its own JSON file next to the reports, never in the scanned
source. Findings are matched by their stable id (rule, rule version, record
revision), so:

- the same problem found again keeps its status and notes;
- a record that changes revision is a new finding. The old one is recorded as
  `resolved` by the rescan, because the thing it described no longer exists;
- a false-positive suppression applies until `expires`. After that the finding
  is open again, because a suppression nobody renews should not hide a finding
  forever;
- a changed rule version is a new finding, so a suppression made under one
  rule does not silently cover a different one.
"""

from __future__ import annotations

__stability__ = "beta"

import json
from pathlib import Path
from typing import Any

TRIAGE_SCHEMA = "memory-fabric.scan-triage.v1"
STATUSES = ("open", "acknowledged", "false_positive", "fixed", "resolved")


class TriageError(ValueError):
    pass


def load(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {"schema": TRIAGE_SCHEMA, "findings": {}}
    data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    if data.get("schema") != TRIAGE_SCHEMA:
        raise TriageError(f"{p} is not a scan triage file")
    return data


def save(path: str | Path, data: dict[str, Any]) -> None:
    p = Path(path)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def apply(data: dict[str, Any], report: dict[str, Any], *, now_ms: int) -> dict[str, Any]:
    """Fold a new report into triage state; annotate each finding with its triage view."""
    seen = {f["id"] for f in report["findings"]}
    complete = report["completeness"]["status"] == "complete"
    for finding in report["findings"]:
        entry = data["findings"].setdefault(finding["id"], {
            "status": "open", "rule": finding["rule"], "first_seen": now_ms, "notes": [],
            "history": [{"at": now_ms, "event": "found"}]})
        entry["last_seen"] = now_ms
        if entry["status"] == "resolved":
            entry["status"] = "open"
            entry["history"].append({"at": now_ms, "event": "reappeared"})
        until = entry.get("suppressed_until")
        if entry["status"] == "false_positive" and until is not None and until <= now_ms:
            entry["status"] = "open"
            entry.pop("suppressed_until", None)
            entry["history"].append({"at": now_ms, "event": "suppression expired"})
        finding["triage"] = {"status": entry["status"], "notes": len(entry["notes"]),
                             "suppressed_until": entry.get("suppressed_until")}
    # Only a complete scan can say a finding is gone: a partial one may not have
    # reached the record.
    if complete:
        for fid, entry in data["findings"].items():
            if fid not in seen and entry["status"] not in ("resolved",):
                entry["history"].append({"at": now_ms, "event": "not found by complete scan",
                                         "previous_status": entry["status"]})
                entry["status"] = "resolved"
    return data


def set_status(data: dict[str, Any], finding_id: str, status: str, *, by: str, now_ms: int,
               note: str | None = None, expires_ms: int | None = None) -> dict[str, Any]:
    if status not in STATUSES or status == "resolved":
        raise TriageError(f"status must be one of {[s for s in STATUSES if s != 'resolved']}")
    if not by.strip():
        raise TriageError("a triage change needs who made it")
    entry = data["findings"].get(finding_id)
    if entry is None:
        raise TriageError(f"no finding {finding_id} in this triage file")
    if status == "false_positive":
        if expires_ms is None:
            raise TriageError("a false-positive suppression needs an expiry")
        if expires_ms <= now_ms:
            raise TriageError("the expiry must be in the future")
        entry["suppressed_until"] = expires_ms
    else:
        entry.pop("suppressed_until", None)
    entry["history"].append({"at": now_ms, "event": "status", "from": entry["status"],
                             "to": status, "by": by})
    entry["status"] = status
    if note:
        entry["notes"].append({"at": now_ms, "by": by, "text": note})
    return data


def active(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Findings not suppressed, acknowledged-but-open included."""
    return [f for f in report["findings"]
            if (f.get("triage") or {}).get("status", "open") not in ("false_positive", "fixed")]
