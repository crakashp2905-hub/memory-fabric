"""NMO checklist 12 (NMO-264): a machine-readable qualification matrix, generated from the
status doc's own GO/HOLD table so the two can never silently disagree."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class QualificationMatrix(unittest.TestCase):
    def test_generated_matrix_is_current(self) -> None:
        done = subprocess.run(
            [sys.executable, "neural/tools/gen_qualification_matrix.py", "--check"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_every_status_used_is_in_the_checklists_own_vocabulary(self) -> None:
        matrix = json.loads((ROOT / "research/nmo_qualification_matrix.json")
                             .read_text(encoding="utf-8"))
        allowed = set(matrix["statuses"])
        self.assertEqual(allowed, {"PASS", "FAIL", "HOLD", "NOT_RUN",
                                    "BLOCKED_EXTERNAL", "NOT_APPLICABLE"})
        for gate in matrix["gates"]:
            self.assertIn(gate["status"], allowed)

    def test_matrix_covers_all_nine_release_gates_g0_through_g8(self) -> None:
        matrix = json.loads((ROOT / "research/nmo_qualification_matrix.json")
                             .read_text(encoding="utf-8"))
        gate_ids = {g["gate"].split()[0] for g in matrix["gates"]}
        self.assertEqual(gate_ids, {f"G{i}" for i in range(9)})

    def test_a_gate_not_yet_satisfied_is_never_reported_as_pass(self) -> None:
        matrix = json.loads((ROOT / "research/nmo_qualification_matrix.json")
                             .read_text(encoding="utf-8"))
        by_gate = {g["gate"]: g for g in matrix["gates"]}
        self.assertEqual(by_gate["G8 Release"]["status"], "HOLD")


if __name__ == "__main__":
    unittest.main()
