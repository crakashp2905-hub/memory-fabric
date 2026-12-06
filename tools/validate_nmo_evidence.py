"""Validate the NMO checklist ledger's evidence (checklist 12, NMO-266: "block qualified
claims if mandatory evidence is absent, stale, dirty-tree-only or failing").

Until this tool existed, nothing checked that a ledger item's `evidence`/`tests` fields
pointed at anything real: a path could be renamed or deleted, a test id could go stale, or a
file could exist only in the dirty working tree without ever being committed, and the ledger
would still claim the item DONE. This tool catches all three:

* absent/stale  -- every path-shaped `evidence` or `tests` entry must exist on disk.
* dirty-tree-only -- every such path must also be tracked by git (`git ls-files`), so a claim
  can't rest on a file nobody committed.
* failing -- every `tests` entry under ``tests/`` (a pytest node id) is actually collected and
  run; a failing or uncollectable one fails this tool. A `tests` entry naming a script meant to
  be run directly (e.g. ``tools/mutation_check.py``) is checked for existence/tracking only.

    python tools/validate_nmo_evidence.py           # validate research/checklist/nmo-ledger.json
    python tools/validate_nmo_evidence.py --ledger other.json   # validate a different file (tests)

Items whose `evidence`/`tests` are empty, or whose entries are prose rather than a path (no
``/`` or ``\\``), are not claims this tool can check and are left alone -- NMO-013/131/158/193's
own notes are themselves the evidence for those items, which this tool does not second-guess.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# NMO-266's own ledger entry names this file's test class as its evidence (the same
# pattern ReleaseSeparation uses for itself in tests/test_release_guards.py). That class
# includes a test that calls validate(), which would otherwise spawn a pytest subprocess
# that re-collects that same class -- re-running that test, which calls validate() again,
# spawning another subprocess, without end. This guard breaks the cycle: a nested
# invocation (recognized by the env var it sets on its own subprocess) skips the
# test-execution step entirely, since the outer invocation already covers it.
_NESTED_GUARD_ENV = "MEMORY_FABRIC_NMO_EVIDENCE_VALIDATOR_NESTED"


def _tracked_files() -> set[str]:
    done = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return set(done.stdout.splitlines())


def _is_path_entry(entry: str) -> bool:
    return "/" in entry or "\\" in entry


def validate(ledger_path: Path) -> list[str]:
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    tracked = _tracked_files()
    violations: list[str] = []
    test_node_ids: list[tuple[str, str]] = []

    for item in ledger["items"]:
        item_id = item["id"]
        for entry in item.get("evidence", []):
            if not _is_path_entry(entry):
                continue
            # git ls-files always reports forward-slash paths, even on Windows; normalize
            # so a backslash-separated path (e.g. from str(Path.relative_to(...)) on
            # Windows) still compares correctly against `tracked`.
            path = entry.split("::", 1)[0].replace("\\", "/")
            if not (ROOT / path).exists():
                violations.append(f"{item_id}: evidence path does not exist: {entry!r}")
            elif path not in tracked:
                violations.append(f"{item_id}: evidence path is not committed (dirty-tree-only): {entry!r}")
        for entry in item.get("tests", []):
            if not _is_path_entry(entry):
                continue
            path = entry.split("::", 1)[0].replace("\\", "/")
            if not (ROOT / path).exists():
                violations.append(f"{item_id}: test reference does not exist: {entry!r}")
            elif path not in tracked:
                violations.append(f"{item_id}: test reference is not committed (dirty-tree-only): {entry!r}")
            elif path.startswith("tests/"):
                # Only files under tests/ are pytest node ids; a `tests` entry naming a
                # tool script (e.g. tools/mutation_check.py, run directly, not collected)
                # is checked for existence/tracking above but not pytest-collected here.
                test_node_ids.append((item_id, entry))

    if test_node_ids and not os.environ.get(_NESTED_GUARD_ENV):
        node_ids = sorted({node for _, node in test_node_ids})
        env = dict(os.environ, **{_NESTED_GUARD_ENV: "1"})
        run = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *node_ids],
            cwd=ROOT, capture_output=True, text=True, env=env,
        )
        if run.returncode != 0:
            tail = "\n".join(run.stdout.splitlines()[-40:])
            violations.append(
                f"referenced tests are not all passing (exit {run.returncode}):\n{tail}"
            )

    return violations


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", type=Path, default=ROOT / "research/checklist/nmo-ledger.json")
    args = parser.parse_args()

    violations = validate(args.ledger)
    if violations:
        print(f"{len(violations)} evidence violation(s):")
        for v in violations:
            print(f"  - {v}")
        return 1
    print("all referenced evidence exists, is committed, and all referenced tests pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
