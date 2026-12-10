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
            [sys.executable, "archive/neural/tools/gen_qualification_matrix.py", "--check"],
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

    def test_gates_only_pass_in_dependency_order(self) -> None:
        """checklist 12 (NMO-270): 'work in dependency order.' G8 Release's own reason field
        already says in words that it 'cannot pass while G1-G7 are open' -- this generalizes
        that into a structural check over every gate, not just G8: once any gate in the
        ordered G0..G8 sequence is not PASS, no later gate may be PASS either, whatever its
        own individual evidence looks like."""
        matrix = json.loads((ROOT / "research/nmo_qualification_matrix.json")
                             .read_text(encoding="utf-8"))
        by_index = sorted(matrix["gates"], key=lambda g: int(g["gate"].split()[0][1:]))
        blocked_at: str | None = None
        for gate in by_index:
            if blocked_at is not None:
                self.assertNotEqual(
                    gate["status"], "PASS",
                    f"{gate['gate']} is PASS after {blocked_at} failed to reach PASS -- "
                    "release gates must be satisfied in dependency order")
            if gate["status"] != "PASS":
                blocked_at = gate["gate"]

    def test_release_decisions_are_categorical_not_a_weighted_score(self) -> None:
        """checklist 12 (NMO-269): 'keep release approval separate from a weighted progress
        score.' Each gate's decision is one of the checklist's own named statuses, never a
        number derived from how many ledger items are DONE -- so no gate, and no field on a
        gate, may be numeric."""
        matrix = json.loads((ROOT / "research/nmo_qualification_matrix.json")
                             .read_text(encoding="utf-8"))
        for gate in matrix["gates"]:
            for key, value in gate.items():
                self.assertNotIsInstance(
                    value, (int, float),
                    f"{gate['gate']}.{key} is numeric ({value!r}); a release gate's decision "
                    "must be a named status, not a score")


if __name__ == "__main__":
    unittest.main()
