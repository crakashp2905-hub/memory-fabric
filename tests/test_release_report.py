"""The release report derives gate verdicts from the ledger alone, with no score that overrides a gate."""

from __future__ import annotations

import copy
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
_spec = importlib.util.spec_from_file_location("release_report", ROOT / "tools" / "release_report.py")
assert _spec and _spec.loader
report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report)


class ReleaseReport(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = report.cl.parse_spec()
        self.ledger = report.cl.load()

    def _all(self, status: str) -> dict:
        ledger = copy.deepcopy(self.ledger)
        for task in ledger["tasks"].values():
            task["status"] = status
        return ledger

    def test_every_task_belongs_to_exactly_one_gate(self) -> None:
        owner = report.assign(self.spec)
        self.assertEqual(set(owner), set(self.spec["tasks"]))
        self.assertEqual(owner["CP14-02"], "R1")
        self.assertEqual(owner["CP14-08"], "R5")
        self.assertEqual(owner["CP14-10"], "R8")
        self.assertEqual(owner["CP16-04"], "R5")
        self.assertEqual(owner["CP03-01"], "R2")
        self.assertEqual(set(owner.values()), set(report.GATES))

    def test_a_gate_passes_only_when_every_task_is_done(self) -> None:
        v = report.verdicts(self._all("DONE"), self.spec)
        self.assertEqual({d["verdict"] for d in v["gates"].values()}, {"PASS"})
        self.assertEqual(v["release"], "PASS")

    def test_one_unfinished_task_holds_its_gate_and_the_release(self) -> None:
        ledger = self._all("DONE")
        ledger["tasks"]["CP06-12"]["status"] = "IN_PROGRESS"
        v = report.verdicts(ledger, self.spec)
        self.assertEqual(v["gates"]["R4"]["verdict"], "HOLD")
        self.assertEqual(v["gates"]["R4"]["blockers"], ["CP06-12"])
        self.assertEqual(v["release"], "HOLD")

    def test_no_share_of_done_tasks_overrides_a_failed_task(self) -> None:
        ledger = self._all("DONE")
        ledger["tasks"]["CP03-05"]["status"] = "FAILED"
        v = report.verdicts(ledger, self.spec)
        self.assertEqual(v["gates"]["R2"]["verdict"], "FAIL")
        self.assertEqual(v["release"], "FAIL")
        self.assertNotIn("score", str(v).lower())

    def test_deferred_holds_and_p1_p2_do_not_hold_the_release(self) -> None:
        ledger = self._all("DONE")
        ledger["tasks"]["CP16-02"]["status"] = "DEFERRED"
        self.assertEqual(report.verdicts(ledger, self.spec)["gates"]["R8"]["verdict"], "HOLD")
        ledger = self._all("DONE")
        for tid, task in self.spec["tasks"].items():
            if task["section"] in ("07", "12"):
                ledger["tasks"][tid]["status"] = "NOT_STARTED"
        v = report.verdicts(ledger, self.spec)
        self.assertEqual((v["gates"]["R6"]["verdict"], v["gates"]["R7"]["verdict"]), ("HOLD", "HOLD"))
        self.assertEqual(v["release"], "PASS")

    def test_the_committed_page_is_current(self) -> None:
        self.assertEqual(report.PAGE.read_text(encoding="utf-8"),
                         report.render(self.ledger, self.spec))
        page = report.PAGE.read_text(encoding="utf-8")
        self.assertIn("## Rollback", page)
        self.assertIn("**Supported release:", page)


if __name__ == "__main__":
    unittest.main()
