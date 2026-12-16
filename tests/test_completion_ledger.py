"""The product-completion ledger stays valid and refuses statuses its evidence cannot carry."""

from __future__ import annotations

import copy
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("completion_ledger", ROOT / "tools" / "completion_ledger.py")
assert _spec and _spec.loader
ledger_tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ledger_tool)


class CompletionLedger(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = ledger_tool.parse_spec()
        self.ledger = ledger_tool.load()

    def test_every_checkbox_has_a_stable_id(self) -> None:
        self.assertEqual(len(self.spec["tasks"]), 175)
        self.assertEqual(self.spec["tasks"]["CP03-01"]["section"], "03")
        self.assertTrue(self.spec["tasks"]["CP03-01"]["text"].startswith("Define adapter read contract"))
        self.assertTrue(self.spec["tasks"]["CP18-06"]["text"].startswith("Produce final release report"))

    def test_the_committed_ledger_is_valid_and_rendered(self) -> None:
        self.assertEqual(ledger_tool.validate(self.ledger, self.spec, history=False), [])
        self.assertEqual(ledger_tool.PAGE.read_text(encoding="utf-8"),
                         ledger_tool.render(self.ledger, self.spec))

    def _errors_for(self, tid: str, **task: object) -> list[str]:
        ledger = copy.deepcopy(self.ledger)
        ledger["tasks"][tid] = {"class": "NEW", **task}
        return ledger_tool.validate(ledger, self.spec, history=False)

    def test_done_needs_evidence_a_test_and_a_commit(self) -> None:
        errors = self._errors_for("CP03-01", status="DONE")
        self.assertTrue(any("names no evidence" in e for e in errors))
        self.assertTrue(any("names no test" in e for e in errors))
        self.assertTrue(any("verified_sha" in e for e in errors))

    def test_references_must_exist(self) -> None:
        errors = self._errors_for("CP03-01", status="DONE", evidence=["docs/nope.md"],
                                  tests=["tests/test_nope.py"], verified_sha="0" * 40)
        self.assertTrue(any("docs/nope.md does not exist" in e for e in errors))
        self.assertTrue(any("tests/test_nope.py does not exist" in e for e in errors))

    def test_blocked_needs_what_it_is_blocked_on(self) -> None:
        errors = self._errors_for("CP03-01", status="BLOCKED_EXTERNAL")
        self.assertTrue(any("needs blocked_on" in e for e in errors))

    def test_reuse_names_the_code_it_reuses(self) -> None:
        ledger = copy.deepcopy(self.ledger)
        ledger["tasks"]["CP03-01"] = {"status": "NOT_STARTED", "class": "REUSE"}
        self.assertTrue(any("REUSE names no existing code" in e
                            for e in ledger_tool.validate(ledger, self.spec, history=False)))

    def test_unknown_statuses_and_missing_tasks_are_refused(self) -> None:
        ledger = copy.deepcopy(self.ledger)
        ledger["tasks"]["CP03-01"]["status"] = "PASSED"
        del ledger["tasks"]["CP03-02"]
        errors = ledger_tool.validate(ledger, self.spec, history=False)
        self.assertTrue(any("'PASSED' is not one of" in e for e in errors))
        self.assertTrue(any("CP03-02: in the spec but not in the ledger" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
