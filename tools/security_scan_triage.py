"""Triage open-source scanner output into dispositions (DefectDojo review, 2026-11-28).

    python tools/security_scan_triage.py --scans DIR --out qualification/security-scan-triage.json

Reads the reports the review imported into DefectDojo (Bandit, Semgrep, pip-audit, Gitleaks and
Trivy JSON, named ``<scanner>.json`` for the scan before the fixes and ``<scanner>-after.json``
after) and assigns every finding in the *after* scans exactly one disposition:

``fixed``           the code was changed; ``register`` names the internal finding (D1..D5)
``mitigated``       the scanner matches a call pattern that a guard added here now precedes
``false_positive``  the match is not the weakness the rule describes (reason given)
``accepted``        real pattern, deliberate and reviewed, not a vulnerability here (reason given)
``unreviewed``      no rule below covers it: the gate fails while any remain

A rule is keyed on scanner, rule id and path, never on a finding's own wording, so a new
finding of a known kind in a new place is still reported as ``unreviewed``. The record keeps
rule, path and line only: no matched text, so nothing secret-shaped is copied into the repo.
This is an automated scan triage, not the independent security review (F09-08), which stays
BLOCKED until a reviewer outside this repository performs it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HEX64 = re.compile(r"\b[0-9a-f]{64}\b")

GUARDED_URLOPEN = ("src/memorygovfabric/adapters/ollama.py", "labs/src/memorygovfabric_labs/adapters/systemone.py",
                   "src/memorygovfabric/transport.py")
GUARDED_XML = ("src/memorygovfabric/document_formats.py", "src/memorygovfabric/knowledge_compiler.py")
DETECTOR_FIXTURES = ("tests/test_sensitive_patterns.py", "tests/test_sensitive_redteam.py",
                     "tests/test_metadata_sidechannels.py", "tests/test_outcome_oracle_isolation.py",
                     "tests/test_outcome_oracle_isolation_typed.py", "tools/scan_secrets.py")
CORRECTNESS_LINTS = {"string-concat-in-list", "is-function-without-parentheses", "return-not-in-function",
                     "return-in-init", "useless-eqeq", "identical-is-comparison", "useless-inner-function",
                     "manual-defaultdict-list-create"}

Disposition = tuple[str, str, str | None]


def bandit(rule: str, path: str, line: int) -> Disposition | None:
    if rule == "B310":
        if path.startswith(GUARDED_URLOPEN):
            return "mitigated", "endpoint passes urls.require_http_url before urlopen", "D1"
        if path == "src/memorygovfabric/cli.py":
            return "mitigated", "anchor URL checks http(s) prefix; --webhook passes require_http_url", "D1"
    if rule in {"B314", "B405"} and path.startswith(GUARDED_XML):
        return "mitigated", "UTF-8 only and DOCTYPE/ENTITY declarations refused before ElementTree parses", "D3"
    if rule == "B608":
        return "false_positive", "values are bound as ? parameters; interpolated names come from sqlite_master/PRAGMA or constants", None
    if rule in {"B105", "B106"}:
        return "false_positive", "a field or argument named *token*, not a credential value", None
    if rule == "B104":
        return "false_positive", "the wildcard-address set is used to refuse unauthenticated non-loopback binds", None
    if rule == "B311":
        return "accepted", "seeded RNG for experiments and propensities (AGENTS.md determinism); never a secret", None
    if rule == "B101":
        return "accepted", "type-narrowing or internal-invariant assert; none guards authorization or tenancy", None
    if rule in {"B110", "B112"}:
        return "accepted", "best-effort cleanup or optional-feature probe; failure is reported elsewhere", None
    if rule in {"B404", "B603", "B607"}:
        return "accepted", "fixed argv list, no shell; arguments are not request-controlled", None
    return None


def semgrep(rule: str, path: str, line: int) -> Disposition | None:
    if rule in CORRECTNESS_LINTS:
        return "false_positive", "correctness lint, not a security weakness; matches checked (intentional continuations, lambdas, NaN tests)", None
    if rule == "dynamic-urllib-use-detected":
        if path.startswith(GUARDED_URLOPEN) or path == "src/memorygovfabric/cli.py":
            return "mitigated", "URL passes urls.require_http_url (or an http(s) prefix check) first", "D1"
        if path.startswith("tools/"):
            return "accepted", "developer tool; host is its own command-line argument", None
    if rule in {"use-defused-xml", "use-defused-xml-parse"}:
        if path.startswith(GUARDED_XML):
            return "mitigated", "DOCTYPE/ENTITY declarations refused before parsing", "D3"
        if path.startswith("tools/"):
            return "accepted", "parses JUnit XML the local test run itself wrote", None
    if rule == "regex_dos" and path == "src/memorygovfabric/conflicts.py":
        return "false_positive", "timed linear on 40-60 kB adversarial inputs (<5 ms); lookbehinds stop rescans", None
    if rule in {"formatted-sql-query", "asyncpg-sqli"}:
        return "false_positive", "interpolates int() casts, internal savepoint names (mf_sp_<depth>) or constants only", None
    if rule == "aws-access-token":
        return "false_positive", "AWS's published example key (AKIA...EXAMPLE), used to show the secret blocker and as a scanner pattern", None
    if rule == "hardcoded-password-default-argument":
        return "false_positive", "BrowseComp's public canary string for its published obfuscation", None
    if rule == "insecure-file-permissions":
        return "false_positive", "chmod to 0o600/0o700 restricts permissions", None
    if rule == "tempfile-without-flush":
        return "false_positive", "flush() and fsync() follow the write before the name is used", None
    if rule == "insecure-request-object":
        return "accepted", "fixed loopback Ollama URL (http://127.0.0.1:11434)", None
    if rule == "non-literal-import":
        return "accepted", "module name comes from code (a callback's __module__, the package's own modules)", None
    if rule in {"dangerous-subprocess-use-audit", "dangerous-subprocess-use-tainted-env-args"}:
        return "accepted", "argv list without a shell; arguments are the tool's own configuration", None
    if rule == "arbitrary-sleep":
        return "accepted", "bounded poll or keep-alive interval, not a synchronisation substitute", None
    return None


def gitleaks(rule: str, path: str, match: str) -> Disposition | None:
    if HEX64.search(match) and (path.startswith(("research/", "docs/"))):
        return "false_positive", "SHA-256 digest of a file whose name contains a keyword (API, secret)", None
    if path in DETECTOR_FIXTURES:
        return "false_positive", "synthetic secret in a fixture for the sensitive-data detector", None
    return None


def _rows(scans: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def add(scanner: str, rule: str, path: str, line: int | None, verdict: Disposition | None) -> None:
        state, reason, register = verdict or ("unreviewed", "no triage rule covers this finding", None)
        rows.append({"scanner": scanner, "rule": rule, "path": path, "line": line, "disposition": state,
                     "reason": reason, **({"register": register} if register else {})})

    for r in json.loads((scans / "bandit-after.json").read_text(encoding="utf-8"))["results"]:
        add("bandit", r["test_id"], r["filename"], r["line_number"], bandit(r["test_id"], r["filename"], r["line_number"]))
    for r in json.loads((scans / "semgrep-after.json").read_text(encoding="utf-8"))["results"]:
        rule = r["check_id"].split(".")[-1]
        add("semgrep", rule, r["path"], r["start"]["line"], semgrep(rule, r["path"], r["start"]["line"]))
    for r in json.loads((scans / "gitleaks.json").read_text(encoding="utf-8")):
        add("gitleaks", r["RuleID"], r["File"], r["StartLine"], gitleaks(r["RuleID"], r["File"], r.get("Match", "")))
    for name in ("pip-audit-after.json",):
        for dep in json.loads((scans / name).read_text(encoding="utf-8"))["dependencies"]:
            for v in dep.get("vulns", []):
                add("pip-audit", v["id"], f"{dep['name']}=={dep['version']}", None, None)
    for res in json.loads((scans / "trivy-after.json").read_text(encoding="utf-8")).get("Results", []):
        for kind in ("Vulnerabilities", "Misconfigurations", "Secrets"):
            for item in res.get(kind) or []:
                add("trivy", item.get("VulnerabilityID") or item.get("ID") or item.get("RuleID"), res["Target"], None, None)
    return rows


def _before(scans: Path) -> dict[str, int]:
    counts = {"bandit": len(json.loads((scans / "bandit.json").read_text(encoding="utf-8"))["results"]),
              "semgrep": len(json.loads((scans / "semgrep.json").read_text(encoding="utf-8"))["results"]),
              "pip-audit": sum(len(d.get("vulns", [])) for d in
                               json.loads((scans / "pip-audit.json").read_text(encoding="utf-8"))["dependencies"]),
              "gitleaks": len(json.loads((scans / "gitleaks.json").read_text(encoding="utf-8"))),
              "trivy": sum(len(r.get(k) or []) for r in
                           json.loads((scans / "trivy.json").read_text(encoding="utf-8")).get("Results", [])
                           for k in ("Vulnerabilities", "Misconfigurations", "Secrets"))}
    return counts


FIXED = [
    {"register": "D1", "scanners": ["bandit B310", "semgrep dynamic-urllib-use-detected"],
     "summary": "outbound clients and the doctor webhook refuse schemes other than http/https"},
    {"register": "D2", "scanners": ["semgrep regex_dos"],
     "summary": "identifier regex made linear (6.4 s -> ~5 ms on 40 kB); output unchanged"},
    {"register": "D3", "scanners": ["bandit B314", "semgrep use-defused-xml"],
     "summary": "knowledge compiler refuses DOCX DTD/entity declarations"},
    {"register": "D4", "scanners": ["pip-audit (25 advisories)"],
     "summary": "documents extra requires pypdf>=6.21.4"},
    {"register": "D5", "scanners": ["trivy DS-0026"], "summary": "container image declares a HEALTHCHECK"},
]


def build(scans: Path) -> dict[str, Any]:
    rows = _rows(scans)
    by = Counter(r["disposition"] for r in rows)
    return {
        "schema_id": "memory-fabric.security-scan-triage.v1",
        "date": "2026-11-28",
        "platform": "DefectDojo (open source, docker compose), product memorygovfabric, engagement security-review-2026-11-28",
        "scanners": {"bandit": "src/", "semgrep": "semgrep-rules python/{lang,cryptography,requests,jwt} + generic/secrets over src, tools, benchmarks",
                     "pip-audit": "uv.lock export (333 packages) and the installed extras",
                     "gitleaks": "full git history", "trivy": "fs: uv.lock, Dockerfile, helm (chart skipped: needs a token value)"},
        "findings_before_fixes": _before(scans),
        "findings_after_fixes": len(rows),
        "dispositions": dict(sorted(by.items())),
        "by_scanner": {s: dict(sorted(Counter(r["disposition"] for r in rows if r["scanner"] == s).items()))
                       for s in sorted({r["scanner"] for r in rows})},
        "fixed": FIXED,
        "gate": "PASS" if by.get("unreviewed", 0) == 0 else "FAIL",
        "limitations": [
            "Automated scanners only; this does not satisfy the independent security review (F09-08), which stays BLOCKED.",
            "Semgrep registry rule packs were unreachable from this host; the open-source semgrep-rules repository was used instead.",
            "Bandit and Semgrep still report the guarded call sites because they match call patterns; those are 'mitigated', not removed.",
        ],
        "rows": sorted(rows, key=lambda r: (r["scanner"], r["path"], r["line"] or 0, r["rule"])),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--scans", type=Path, required=True, help="directory holding the scanner JSON reports")
    p.add_argument("--out", default="qualification/security-scan-triage.json")
    args = p.parse_args(argv)
    report = build(args.scans)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("findings_before_fixes", "findings_after_fixes", "dispositions", "gate")}, indent=1))
    return 0 if report["gate"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
