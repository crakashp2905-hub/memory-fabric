#!/usr/bin/env python3
"""The release report by gate, computed from the completion ledger (checklist §17, §18).

    python tools/release_report.py --write    # regenerate docs/product/completion/RELEASE_REPORT.md
    python tools/release_report.py --check    # fail if the page is stale
    python tools/release_report.py --json     # the verdicts as JSON

Each gate R0–R8 covers a fixed set of ledger tasks (``GATES`` below; every task
belongs to exactly one gate). A gate's verdict follows from its tasks' statuses
and nothing else:

* **FAIL** if any task is FAILED;
* **PASS** if every task is DONE or NOT_APPLICABLE;
* **HOLD** otherwise, listing each task that is not done and why.

There is no score. Counts are shown for orientation, but no share of tasks done
can turn a HOLD or FAIL into a PASS (§18: "A weighted score cannot override a
failed hard gate"). A DEFERRED task holds its gate too: deferring work does not
make a gate pass, it narrows what may be claimed.

The supported release (§17) needs R0–R5 and R8. R6 (P1) and R7 (P2) qualify
further capabilities and do not hold a narrowly scoped release, but no
capability in them may be claimed until its own gate passes.

The page records the ledger's sha256, so it goes stale whenever the ledger
changes; it names no commit of its own, since writing it would change HEAD.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import completion_ledger as cl  # noqa: E402

PAGE = cl.ROOT / "docs" / "product" / "completion" / "RELEASE_REPORT.md"

# Gate -> (title, scope, evidence the checklist requires, sections, extra task ids).
# Section 14 is split: its release-blocking security items are core closure (R1),
# its operational items are R5, and the independent assessment is R8. CP16-04
# (staging) is R5. Section 13 (unified product experience) is part of the
# supported release, so it sits in R8 with distribution and validation.
_R1_14 = ("CP14-01", "CP14-02", "CP14-05", "CP14-09")
_R5 = ("CP14-03", "CP14-04", "CP14-06", "CP14-07", "CP14-08", "CP16-04")
GATES: dict[str, dict[str, Any]] = {
    "R0": {"title": "Baseline", "scope": "all",
           "requires": "exact SHA, inventory, passing required regression gates",
           "sections": ("00", "01", "18"), "tasks": ()},
    "R1": {"title": "Core closure", "scope": "core",
           "requires": "security/correction/action/erasure/migration tests, capacity evidence",
           "sections": ("02",), "tasks": _R1_14},
    "R2": {"title": "Discover", "scope": "scanner",
           "requires": "scanner read-only contract, fixture precision/recall, report usability",
           "sections": ("03",), "tasks": ()},
    "R3": {"title": "Recover", "scope": "incident",
           "requires": "blast radius + incident end-to-end, partial failure and authorization tests",
           "sections": ("04", "05"), "tasks": ()},
    "R4": {"title": "Integrate", "scope": "gateway",
           "requires": "real provider contract and reconciliation, coverage disclosure",
           "sections": ("06",), "tasks": ()},
    "R5": {"title": "Operate", "scope": "deployed profile",
           "requires": "staging, isolation, load, recovery and runbooks",
           "sections": (), "tasks": _R5},
    "R6": {"title": "Extend", "scope": "P1",
           "requires": "policy, chaos, time machine, pull requests and knowledge map separately qualified",
           "sections": ("07", "08", "09", "10", "11"), "tasks": ()},
    "R7": {"title": "Interoperate", "scope": "P2",
           "requires": "passport verification and revocation tests",
           "sections": ("12",), "tasks": ()},
    "R8": {"title": "Release", "scope": "supported release",
           "requires": "independent review, real pilot, authorized signoff, signed artifacts",
           "sections": ("13", "15", "16"), "tasks": ("CP14-10",)},
}
RELEASE_NEEDS = ("R0", "R1", "R2", "R3", "R4", "R5", "R8")
PASSING = {"DONE", "NOT_APPLICABLE"}

ROLLBACK = [
    "Nothing has been tagged or published, so there is no release to withdraw "
    "(CP02-12, CP16-06). A deployment from this source rolls back as "
    "[OPERATIONS.md §5](../../OPERATIONS.md#5-rollback) describes:",
    "- **Same schema:** reinstall the previous wheel.",
    "- **Back past a schema version:** restore the store from a backup taken on "
    "that version; stores are not downgradeable. CI's `rollback` job runs this "
    "drill on every push (`experiments/rollback_drill.py --old-ref v0.11.0`).",
    "- **Gateway:** `MemoryGateway.set_mode` back to `observe` (needs `administer`, "
    "audited) stops the gateway withholding or refusing; the provider keeps its data. "
    "`TenantProviders.revoke` cuts one tenant's provider access.",
    "- **Erasure is not reversible**, by design.",
]


def assign(spec: dict[str, Any]) -> dict[str, str]:
    """Each task id -> its gate. Raises if a task is in none or in two."""
    owner: dict[str, str] = {}
    explicit = {t: g for g, d in GATES.items() for t in d["tasks"]}
    for tid, task in spec["tasks"].items():
        gates = [g for g, d in GATES.items() if task["section"] in d["sections"]]
        if tid in explicit:
            gates = [explicit[tid]]
        if len(gates) != 1:
            raise ValueError(f"{tid} belongs to {gates or 'no gate'}")
        owner[tid] = gates[0]
    return owner


def verdicts(ledger: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    owner = assign(spec)
    gates: dict[str, Any] = {}
    for gate, d in GATES.items():
        ids = [t for t in spec["tasks"] if owner[t] == gate]
        statuses = {t: ledger["tasks"][t]["status"] for t in ids}
        if any(s == "FAILED" for s in statuses.values()):
            verdict = "FAIL"
        elif all(s in PASSING for s in statuses.values()):
            verdict = "PASS"
        else:
            verdict = "HOLD"
        counts: dict[str, int] = {}
        for s in statuses.values():
            counts[s] = counts.get(s, 0) + 1
        gates[gate] = {
            "title": d["title"], "scope": d["scope"], "requires": d["requires"],
            "verdict": verdict, "tasks": ids, "counts": counts,
            "evidence": [t for t in ids if statuses[t] in PASSING],
            "blockers": [t for t in ids if statuses[t] not in PASSING],
        }
    release = "PASS" if all(gates[g]["verdict"] == "PASS" for g in RELEASE_NEEDS) else (
        "FAIL" if any(gates[g]["verdict"] == "FAIL" for g in RELEASE_NEEDS) else "HOLD")
    return {"gates": gates, "release": release, "release_needs": list(RELEASE_NEEDS)}


def _digest() -> str:
    return hashlib.sha256(cl.LEDGER.read_bytes()).hexdigest()


def _cell(text: str, limit: int = 110) -> str:
    text = text.replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render(ledger: dict[str, Any], spec: dict[str, Any]) -> str:
    v = verdicts(ledger, spec)
    g = v["gates"]
    lines = [
        "# Release report by gate",
        "",
        "Generated by `python tools/release_report.py --write` from the completion "
        "[ledger](ledger.json) (sha256 `" + _digest()[:16] + "`); do not edit by hand. "
        "A gate PASSes only when every task in it is DONE (with evidence, a test and "
        "a verifying commit) or NOT_APPLICABLE; any FAILED task fails it. There is "
        "no score, and no count of finished tasks overrides a gate.",
        "",
        f"**Supported release: {v['release']}.** It needs "
        + ", ".join(f"{r} ({g[r]['verdict']})" for r in RELEASE_NEEDS)
        + ". R6 (P1) and R7 (P2) do not hold a narrowly scoped release; nothing in "
        "them may be claimed until its own gate passes.",
        "",
        "| Gate | Scope | Verdict | Tasks done / total | Not done | Required evidence |",
        "|---|---|---|---:|---:|---|",
    ]
    for gate, d in g.items():
        lines.append(f"| {gate} {d['title']} | {d['scope']} | **{d['verdict']}** | "
                     f"{len(d['evidence'])} / {len(d['tasks'])} | {len(d['blockers'])} | "
                     f"{d['requires']} |")
    for gate, d in g.items():
        lines += ["", f"## {gate} {d['title']}: {d['verdict']}", "",
                  f"Scope: {d['scope']}. Required evidence (§17): {d['requires']}.", ""]
        if d["evidence"]:
            lines += ["Evidence:", "", "| Task | Evidence | Verified at |", "|---|---|---|"]
            for t in d["evidence"]:
                task = ledger["tasks"][t]
                refs = ", ".join(f"`{r}`" for r in task.get("evidence", []) + task.get("tests", []))
                sha = task.get("verified_sha", "")
                lines.append(f"| {t} | {_cell(refs, 400)} | `{sha[:10]}` |")
            lines.append("")
        if d["blockers"]:
            lines += ["Remaining blockers:", "", "| Task | Status | Task text | Blocked on / note |",
                      "|---|---|---|---|"]
            for t in d["blockers"]:
                task = ledger["tasks"][t]
                why = task.get("blocked_on") or task.get("note") or ""
                lines.append(f"| {t} | {task['status']} | {_cell(spec['tasks'][t]['text'])} | "
                             f"{_cell(why, 200)} |")
    lines += ["", "## Rollback", "", *ROLLBACK]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    spec, ledger = cl.parse_spec(), cl.load()
    if args.json:
        print(json.dumps(verdicts(ledger, spec), indent=2))
    if args.write:
        PAGE.write_text(render(ledger, spec), encoding="utf-8")
    if args.check:
        if not PAGE.exists() or PAGE.read_text(encoding="utf-8") != render(ledger, spec):
            print(f"{PAGE.relative_to(cl.ROOT)} is stale; run --write", file=sys.stderr)
            return 1
        print("release report OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
