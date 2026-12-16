"""SECURITY.md's gateway threat table cites tests that exist (checklist CP14-01).

A threat model whose evidence column names a test that was renamed or deleted
reads as covered and is not. Every `tests/<file>.py::<Class>` cited in the
G-rows must resolve to a class in that file, and every test named in
parentheses after it must be defined in the file or in the contract mixin it
inherits from.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("provider credential", "confused deputy", "malicious import", "impersonation",
            "ssrf", "deserialization", "supply chain", "graph leakage", "stale cache",
            "out-of-band")


def _rows() -> list[str]:
    text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if re.match(r"\| GW\d+ \|", line)]


class ThreatTable(unittest.TestCase):
    def test_every_threat_the_checklist_names_has_a_row(self) -> None:
        threats = " ".join(row.split("|")[2].lower() for row in _rows())
        for name in REQUIRED:
            self.assertIn(name, threats, name)

    def test_every_cited_test_exists(self) -> None:
        cited = 0
        for row in _rows():
            evidence = row.split("|")[4]
            for path, cls, extra in re.findall(r"`(tests/[\w/]+\.py)::([A-Z]\w*)`(?: \(([^)]*)\))?",
                                               evidence):
                source = (ROOT / path).read_text(encoding="utf-8")
                self.assertRegex(source, rf"(?m)^class {cls}\b", f"{path}::{cls}")
                mixin = (ROOT / "tests" / "gateway_contract.py").read_text(encoding="utf-8")
                for name in re.findall(r"`(\w+)`", extra or ""):
                    self.assertTrue(re.search(rf"def {name}\b", source + mixin),
                                    f"{path}::{cls}::{name}")
                cited += 1
            for path, name in re.findall(r"`(tests/[\w/]+\.py)::(test_\w+)`", evidence):
                self.assertRegex((ROOT / path).read_text(encoding="utf-8"), rf"def {name}\b")
                cited += 1
        self.assertGreaterEqual(cited, 11)

    def test_every_cited_file_exists(self) -> None:
        for row in _rows():
            for path in re.findall(r"`((?:tests|tools|src)/[\w/.]+\.py)", row):
                self.assertTrue((ROOT / path).is_file(), path)


if __name__ == "__main__":
    unittest.main()
