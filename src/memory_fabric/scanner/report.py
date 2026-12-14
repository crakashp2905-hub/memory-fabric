"""Scan reports: JSON (canonical), text, self-contained HTML and SARIF 2.1.0.

Every format is built from the JSON report, which carries no memory content:
record references, field names, spans and kinds only. "Redacted by default"
is therefore not a mode that can be turned off. There is no raw mode to turn
on. Every format states the scan's completeness first, because a clean report
from a partial scan is the most misleading thing a scanner can produce.
"""

from __future__ import annotations

__stability__ = "beta"

import html
import json
from typing import Any

from .findings import NOT_APPLICABLE, SUSPECTED, UNKNOWN, VERIFIED

_LEVEL = {"critical": "error", "high": "error", "medium": "warning", "low": "note", "info": "note"}


def to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=False, allow_nan=False)


def _headline(report: dict[str, Any]) -> str:
    c = report["completeness"]
    head = f"scan {c['status']}: {c['records_read']} record(s) read"
    if c.get("reason"):
        head += f" ({c['reason']})"
    if c.get("malformed"):
        head += f"; {c['malformed']} malformed row(s)"
    return head


def to_text(report: dict[str, Any], *, limit: int = 50) -> str:
    src = report["source"]
    lines = [f"{src['provider']} {src['instance']}", _headline(report)]
    if src["fields_missing"]:
        lines.append(f"unmapped fields: {', '.join(src['fields_missing'])}")
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for f in report["findings"]:
        by_kind.setdefault(f["kind"], []).append(f)
    for kind in (VERIFIED, SUSPECTED, UNKNOWN, NOT_APPLICABLE):
        items = by_kind.get(kind, [])
        if not items:
            continue
        lines += ["", f"{kind} ({len(items)})"]
        for f in items[:limit]:
            where = (f["evidence"][0].get("record") or {}).get("uri", "source") \
                if f["evidence"] else "source"
            triage = f.get("triage", {}).get("status")
            tag = f" [{triage}]" if triage and triage != "open" else ""
            lines.append(f"  {f['severity']:<8} {f['rule']}  {where}{tag}")
            lines.append(f"           {f['summary']}")
        if len(items) > limit:
            lines.append(f"  ... {len(items) - limit} more (see the JSON report)")
    return "\n".join(lines) + "\n"


def to_html(report: dict[str, Any]) -> str:
    e = html.escape
    src = report["source"]
    rows = []
    for f in report["findings"]:
        where = (f["evidence"][0].get("record") or {}).get("uri", "source") if f["evidence"] else "source"
        detail = "; ".join(x.get("detail") or x.get("field") or "" for x in f["evidence"] if x)
        rows.append(
            f"<tr class='{e(f['kind'])}'><td>{e(f['severity'])}</td><td>{e(f['kind'])}</td>"
            f"<td><code>{e(f['rule'])}</code></td><td><code>{e(where)}</code></td>"
            f"<td>{e(f['summary'])}<details><summary>why and what next</summary>"
            f"<p><b>Basis:</b> {e(f['confidence_basis'])}</p>"
            f"<p><b>Remediation:</b> {e(f['remediation'])}</p>"
            + (f"<p><b>Caveats:</b> {e('; '.join(f['caveats']))}</p>" if f["caveats"] else "")
            + (f"<p><b>Evidence:</b> {e(detail)}</p>" if detail else "")
            + f"<p><code>{e(f['id'])}</code></p></details></td></tr>")
    counts = "".join(f"<li>{e(k)}: {sum(v.values())}</li>" for k, v in report["counts"].items())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Memory health scan</title>
<style>
:root{{--bg:#fff;--fg:#1d1d1f;--muted:#5f6368;--line:#ddd;--bad:#b3261e;--warn:#8a5a00}}
@media (prefers-color-scheme:dark){{:root{{--bg:#16181c;--fg:#e8eaed;--muted:#9aa0a6;--line:#3c4043;--bad:#f28b82;--warn:#fdd663}}}}
body{{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;margin:0 auto;max-width:1100px;padding:16px}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid var(--line);padding:6px;text-align:left;vertical-align:top}}
code{{font-size:13px;word-break:break-all}}.VERIFIED_VIOLATION td:first-child{{color:var(--bad)}}
.SUSPECTED_ANOMALY td:first-child{{color:var(--warn)}}.muted{{color:var(--muted)}}
</style></head><body>
<h1>Memory health scan</h1>
<p><b>{e(_headline(report))}</b></p>
<p class="muted">{e(src['provider'])} · {e(src['instance'])} · consistent snapshot: {e(str(src['consistent_snapshot']))}
 · dependencies instrumented: {e(str(src['dependencies_instrumented']))}
 · decision records: {e(str(src.get('decisions_instrumented', False)))}</p>
<p class="muted">Unmapped fields: {e(', '.join(src['fields_missing']) or 'none')}. This report holds no memory
content: references, fields and kinds only. Suspected findings are candidates for review, not verdicts.</p>
<ul>{counts}</ul>
<table><thead><tr><th>Severity</th><th>Kind</th><th>Rule</th><th>Record</th><th>Finding</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></body></html>
"""


def to_sarif(report: dict[str, Any]) -> str:
    rules = [{"id": r["id"], "name": r["id"], "shortDescription": {"text": r["title"]},
              "properties": {"version": r["version"]}} for r in report["rules"]]
    results = []
    for f in report["findings"]:
        locations = []
        for ev in f["evidence"]:
            record = ev.get("record")
            if record:
                locations.append({"logicalLocations": [{"fullyQualifiedName": record["uri"],
                                                        "kind": "resource"}]})
        results.append({"ruleId": f["rule"], "level": _LEVEL[f["severity"]],
                        "message": {"text": f["summary"]},
                        "partialFingerprints": {"memoryFabricFinding": f["id"]},
                        "locations": locations,
                        "properties": {"kind": f["kind"], "severity": f["severity"],
                                       "confidenceBasis": f["confidence_basis"],
                                       "caveats": f["caveats"]}})
    doc = {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
           "runs": [{"tool": {"driver": {"name": "memory-fabric-scan", "rules": rules}},
                     "results": results,
                     "invocations": [{"executionSuccessful":
                                      report["completeness"]["status"] == "complete",
                                      "properties": report["completeness"]}]}]}
    return json.dumps(doc, indent=2)


def write(report: dict[str, Any], path: str) -> None:
    from pathlib import Path

    p = Path(path)
    suffix = p.suffix.lower()
    text = {".json": to_json, ".html": to_html, ".htm": to_html, ".sarif": to_sarif,
            ".txt": to_text}.get(suffix)
    if text is None:
        raise ValueError(f"unknown report format {suffix!r}: use .json, .html, .sarif or .txt")
    p.write_text(text(report), encoding="utf-8")
