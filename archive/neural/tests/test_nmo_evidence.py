"""checklist 12 (NMO-266): "block qualified claims if mandatory evidence is absent, stale,
dirty-tree-only or failing." tools/validate_nmo_evidence.py is the enforcement; these tests
prove it actually catches each of the three failure modes, not just that it passes today."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import unittest
import unittest.mock as mock
from pathlib import Path

from tools.validate_nmo_evidence import _NESTED_GUARD_ENV, _is_shallow, validate

ROOT = Path(__file__).resolve().parents[1]
LEDGER = json.loads((ROOT / "research/checklist/nmo-ledger.json").read_text(encoding="utf-8"))


def _write(tmp_path: Path, ledger: dict) -> Path:
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(ledger), encoding="utf-8")
    return path


class EvidenceValidation(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_the_real_ledger_currently_has_no_violations(self) -> None:
        self.assertEqual(validate(ROOT / "research/checklist/nmo-ledger.json"), [])

    def test_a_renamed_or_deleted_evidence_path_is_caught(self) -> None:
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["evidence"] = ["src/memory_fabric/this_file_does_not_exist.py"]
        violations = validate(_write(self.tmp_path, ledger))
        self.assertTrue(any("does not exist" in v for v in violations))

    def test_an_uncommitted_dirty_tree_only_file_is_caught(self) -> None:
        scratch = ROOT / "tests" / "_nmo_evidence_scratch_uncommitted.py"
        scratch.write_text("# not committed\n", encoding="utf-8")
        try:
            ledger = copy.deepcopy(LEDGER)
            ledger["items"][0]["evidence"] = [scratch.relative_to(ROOT).as_posix()]
            violations = validate(_write(self.tmp_path, ledger))
            self.assertTrue(any("dirty-tree-only" in v for v in violations))
        finally:
            scratch.unlink()

    def test_a_stale_test_reference_is_caught(self) -> None:
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["tests"] = [
            "tests/test_release_guards.py::ThisClassWasRenamedOrDeleted"
        ]
        violations = validate(_write(self.tmp_path, ledger))
        self.assertTrue(any("not all passing" in v for v in violations))

    def test_a_tool_script_entry_is_checked_for_existence_only_not_pytest_collected(self) -> None:
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["tests"] = ["tools/mutation_check.py"]
        self.assertEqual(validate(_write(self.tmp_path, ledger)), [])

    def test_a_malformed_verified_sha_is_caught(self) -> None:
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["status"] = "DONE"
        ledger["items"][0]["verified_sha"] = "not-a-commit"
        violations = validate(_write(self.tmp_path, ledger))
        self.assertTrue(any("not a 40-hex commit" in v for v in violations))

    def test_a_verified_sha_that_is_not_an_ancestor_of_head_is_caught(self) -> None:
        if _is_shallow():
            self.skipTest("ancestor check is inert on a shallow checkout, as documented")
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["status"] = "DONE"
        ledger["items"][0]["verified_sha"] = "0" * 40
        violations = validate(_write(self.tmp_path, ledger))
        self.assertTrue(any("is not an ancestor of HEAD" in v for v in violations))

    def test_no_done_or_in_progress_item_is_a_placeholder(self) -> None:
        """checklist 12 (NMO-270): 'do not create placeholders and mark them completed.' A
        DONE or IN_PROGRESS item with no evidence/tests pointing at anything real and no
        substantive note explaining itself is exactly that -- a status with nothing behind
        it. Every real item today backs its claim with one or the other; this makes that
        checkable going forward rather than a one-off audit."""
        placeholders = [
            item["id"] for item in LEDGER["items"]
            if item["status"] in ("DONE", "IN_PROGRESS")
            and not item.get("evidence") and not item.get("tests")
            and len((item.get("notes") or "").strip()) < 20
        ]
        self.assertEqual(placeholders, [])

    def test_a_placeholder_completion_is_caught(self) -> None:
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["status"] = "DONE"
        ledger["items"][0]["evidence"] = []
        ledger["items"][0]["tests"] = []
        ledger["items"][0]["notes"] = "done"
        placeholders = [
            item["id"] for item in ledger["items"]
            if item["status"] in ("DONE", "IN_PROGRESS")
            and not item.get("evidence") and not item.get("tests")
            and len((item.get("notes") or "").strip()) < 20
        ]
        self.assertEqual(placeholders, [ledger["items"][0]["id"]])

    def test_a_nested_invocation_does_not_spawn_a_pytest_subprocess(self) -> None:
        """NMO-266's own evidence names this file's EvidenceValidation class, so running
        this class via pytest -- exactly what validate() does for any ``tests/`` entry --
        would otherwise re-run this very test, which calls validate() again, spawning
        another pytest subprocess collecting this same class, without end. The
        nested-invocation guard (an env var validate() sets on its own subprocess) must
        stop that before it starts: confirmed here by spying on subprocess.run and
        asserting no pytest subprocess is spawned when the guard env var is already set,
        even though a real ``tests/`` entry is present."""
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["tests"] = ["tests/test_release_guards.py::ReleaseSeparation"]
        path = _write(self.tmp_path, ledger)
        with mock.patch.dict(os.environ, {_NESTED_GUARD_ENV: "1"}):
            with mock.patch("subprocess.run", wraps=subprocess.run) as spy:
                self.assertEqual(validate(path), [])
                pytest_calls = [c for c in spy.call_args_list if "pytest" in c.args[0]]
                self.assertEqual(pytest_calls, [])

    def test_every_blocked_or_not_applicable_item_reports_why(self) -> None:
        """checklist 12 (NMO-273): 'report blockers instead of manufacturing passing
        evidence.' A BLOCKED_*/NOT_APPLICABLE item has no evidence or tests by definition --
        the work wasn't done -- so its note is the only place a real blocker is reported at
        all. A blank note there would be the thing this rule forbids: a status with no
        accounting for why, silently indistinguishable from one nobody looked at."""
        unexplained = [
            item["id"] for item in LEDGER["items"]
            if (item["status"].startswith("BLOCKED") or item["status"] == "NOT_APPLICABLE")
            and len((item.get("notes") or "").strip()) < 20
        ]
        self.assertEqual(unexplained, [])

    def test_a_blank_blocker_note_is_caught(self) -> None:
        ledger = copy.deepcopy(LEDGER)
        ledger["items"][0]["status"] = "BLOCKED_RESOURCE"
        ledger["items"][0]["notes"] = ""
        unexplained = [
            item["id"] for item in ledger["items"]
            if (item["status"].startswith("BLOCKED") or item["status"] == "NOT_APPLICABLE")
            and len((item.get("notes") or "").strip()) < 20
        ]
        self.assertEqual(unexplained, [ledger["items"][0]["id"]])

    def test_the_changelog_documents_the_nmo_work(self) -> None:
        """checklist 12 (NMO-275): 'update documentation, changelog, task ledger and
        qualification matrix at each milestone.' The task ledger (this file) and the
        qualification matrix (test_generated_matrix_is_current, tests/
        test_neural_qualification_matrix.py) were already kept current at every pass; the
        documentation (archive/docs/NMO_FINAL_STATUS_2026-11-29.md) was too. CHANGELOG.md was not --
        thirty-eight passes of real NMO work across memory-fabric-neural had never been
        reflected in it. This checks the one piece that was actually missing, not the ones
        that were already fine."""
        # The unreleased section plus the newest release: the entry moves into the
        # release section when one is cut, and must not disappear on the way.
        unreleased, latest = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split(
            "## [Unreleased]", 1)[1].split("\n## [", 2)[:2]
        self.assertIn("memory-fabric-neural", unreleased + latest)


if __name__ == "__main__":
    unittest.main()
