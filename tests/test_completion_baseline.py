"""The completion programme's baseline pins a real commit and a real lockfile (CP01-01)."""

from __future__ import annotations

from benchmarks.commit_map import resolve

import hashlib
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "product" / "completion" / "BASELINE.md"
TEXT = DOC.read_text(encoding="utf-8")


def _git(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=60)


class Baseline(unittest.TestCase):
    def pin(self) -> str:
        match = re.search(r"Pinned commit \| `([0-9a-f]{40})`", TEXT)
        self.assertIsNotNone(match, "the baseline must name a 40-hex commit")
        return match.group(1)  # type: ignore[union-attr]

    def test_every_linked_input_exists(self) -> None:
        for target in re.findall(r"\]\(([^)#]+)\)", TEXT):
            if target.startswith("http"):
                continue
            self.assertTrue((DOC.parent / target).resolve().exists(), target)
        for path in re.findall(r"`((?:tools|src|\.github|tests)/[^`]+|uv\.lock)`", TEXT):
            self.assertTrue((ROOT / path).exists(), path)

    def test_the_pin_is_an_ancestor_and_the_lockfile_hash_matches(self) -> None:
        pin = resolve(self.pin())
        if _git("cat-file", "-e", f"{pin}^{{commit}}").returncode != 0:
            self.skipTest("shallow clone: the pinned commit is not present")
        self.assertEqual(_git("merge-base", "--is-ancestor", pin, "HEAD").returncode, 0)
        lock = _git("show", f"{pin}:uv.lock")
        self.assertEqual(lock.returncode, 0)
        recorded = re.search(r"SHA-256 \| `([0-9a-f]{64})`", TEXT)
        self.assertIsNotNone(recorded)
        self.assertEqual(hashlib.sha256(lock.stdout).hexdigest(), recorded.group(1))  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()
