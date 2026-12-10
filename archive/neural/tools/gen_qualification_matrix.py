"""Generate research/nmo_qualification_matrix.json (checklist 12, NMO-264: 'implement
machine-readable qualification matrix with PASS, FAIL, HOLD, NOT_RUN, BLOCKED_EXTERNAL and
NOT_APPLICABLE statuses'). Parsed from the single hand-maintained source of truth --
archive/docs/NMO_FINAL_STATUS_2026-11-29.md's "GO/HOLD per release gate" table -- rather than
hand-duplicated, so the two can never silently disagree: this is the same "generated, cannot
drift" guarantee as tools/gen_reference.py and archive/neural/tools/gen_api_inventory.py, applied to a
status rollup instead of a code signature.

    python archive/neural/tools/gen_qualification_matrix.py           # write
    python archive/neural/tools/gen_qualification_matrix.py --check   # exit 1 if out of date

The status doc's own vocabulary is GO/HOLD (checklist's own words for the table are "an
explicit GO/HOLD per gate"); this generator maps that to the checklist's separately-named
PASS/FAIL/HOLD/NOT_RUN/BLOCKED_EXTERNAL/NOT_APPLICABLE vocabulary (NMO-264) with GO -> PASS and
HOLD -> HOLD -- the only two values the status doc's table currently uses. The other four exist
in the schema and are validated for use, but none is spuriously populated to make the matrix
look more complete than the table it is generated from.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATUS_DOC = ROOT / "docs" / "NMO_FINAL_STATUS_2026-11-29.md"
OUTPUT = ROOT / "research" / "nmo_qualification_matrix.json"
SCHEMA = "memory-fabric-neural-qualification-matrix/1"

#: Checklist 12's own required vocabulary (NMO-264).
STATUSES = ("PASS", "FAIL", "HOLD", "NOT_RUN", "BLOCKED_EXTERNAL", "NOT_APPLICABLE")
_DECISION_MAP = {"GO": "PASS", "HOLD": "HOLD"}

_ROW_RE = re.compile(
    r"^\| (?P<gate>G\d+ [^|]+?) \| \*\*(?P<decision>GO|HOLD)\*\* \| (?P<why>.+?) \|$"
)


def _parse_gate_table() -> list[dict[str, str]]:
    text = STATUS_DOC.read_text(encoding="utf-8")
    text.index("## GO/HOLD per release gate")  # fails loudly if the heading moves/is renamed
    table_start = text.index("| G0 Architecture")
    section = text[table_start:text.index("\n\n", table_start)]
    gates = []
    for line in section.splitlines():
        match = _ROW_RE.match(line.strip())
        if not match:
            continue
        gates.append({
            "gate": match["gate"],
            "status": _DECISION_MAP[match["decision"]],
            "reason": match["why"],
        })
    return gates


def build_matrix() -> dict[str, object]:
    return {
        "schema": SCHEMA,
        "generated_by": "archive/neural/tools/gen_qualification_matrix.py",
        "generated_from": "archive/docs/NMO_FINAL_STATUS_2026-11-29.md#go-hold-per-release-gate",
        "statuses": list(STATUSES),
        "gates": _parse_gate_table(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    matrix = build_matrix()
    rendered = json.dumps(matrix, indent=2) + "\n"

    if args.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != rendered:
            print("research/nmo_qualification_matrix.json is out of date; run "
                  "`python archive/neural/tools/gen_qualification_matrix.py`")
            return 1
        return 0

    OUTPUT.write_text(rendered, encoding="utf-8")
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
