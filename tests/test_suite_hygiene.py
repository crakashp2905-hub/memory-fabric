"""Guard the exact test collection and runner used by CI."""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestCIRunner(unittest.TestCase):
    def test_ci_installs_pinned_pytest_and_collects_entire_tests_tree(self) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("pytest==9.0.3", project["project"]["optional-dependencies"]["test"])
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn('python -m pip install -e ".[test]"', workflow)
        self.assertIn("python -m pytest tests -q", workflow)


class TestMutationJobInstallsEveryPackageItsMutantsNeed(unittest.TestCase):
    """A real CI failure traced to this: tools/mutation_check.py's own baseline check
    (`tests.test_neural_checkpoint_security does not pass unmutated`) failed on the `mutation`
    CI job from the commit that first added a memory_fabric_neural mutant onward, because that
    job's workflow steps only ever installed the core and labs packages -- never `neural` --
    so the test module couldn't even import. Parses the MUTANTS list for every distinct
    top-level package its named test modules belong to, and checks the `mutation:` job's own
    steps install each one, so this exact gap can never silently recur."""

    def test_mutation_job_installs_packages_for_every_mutant_test_module(self) -> None:
        import sys

        sys.path.insert(0, str(ROOT / "tools"))
        import mutation_check

        needed_packages = set()
        for mutant in mutation_check.MUTANTS:
            for test_module in mutant.tests:
                if test_module.split(".")[-1].startswith("test_neural"):
                    needed_packages.add("neural")
                elif test_module.split(".")[-1].startswith("test_"):
                    needed_packages.add("")  # the core/tests tree itself
        # The neural package and its mutants moved to archive/neural/; no mutant may
        # name one of its test modules again without the job installing it.
        self.assertNotIn("neural", needed_packages,
                         "a mutant names an archived memory_fabric_neural test module")

        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        mutation_job = workflow.split("\n  mutation:\n", 1)[1].split("\n  fresh-machine:", 1)[0]
        self.assertIn("pip install -e .", mutation_job,
                      "the mutation job's steps must install the core package its mutants test")


class TestRegressionGatesAndDeliberatelyBrokenControls(unittest.TestCase):
    """checklist 12 (NMO-272): 'run targeted tests, full regression gates and deliberately
    broken controls where applicable.' Targeted tests are the exact pytest node ids every
    ledger item names (NMO-266 already checks those pass); full regression gates are checked
    above (`TestCIRunner`: CI collects and runs the entire tests/ tree). The one piece not yet
    checked anywhere is that the CI `mutation` job actually runs the deliberately-broken-control
    suite rather than just having it exist unused on disk."""

    def test_ci_runs_mutation_check_against_a_nonempty_mutant_set(self) -> None:
        import sys

        sys.path.insert(0, str(ROOT / "tools"))
        import mutation_check

        self.assertGreater(len(mutation_check.MUTANTS), 0,
                            "there must be at least one deliberately-broken-control mutant")
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        mutation_job = workflow.split("\n  mutation:\n", 1)[1].split("\n  fresh-machine:", 1)[0]
        self.assertIn("python tools/mutation_check.py", mutation_job,
                       "the mutation job must actually run the deliberately-broken-control suite")


class TestCitedCountsAreCurrent(unittest.TestCase):
    def test_documents_cite_the_real_count(self) -> None:
        import sys
        sys.path.insert(0, str(ROOT / "tools"))
        import count_tests

        n = count_tests.count()
        for doc, cited in count_tests.cited().items():
            with self.subTest(doc=doc):
                self.assertIsNotNone(cited, f"{doc}: no current test count found")
                self.assertEqual(cited, n, f"{doc} cites {cited} tests; collection has {n}. "
                                 "Fix: python tools/count_tests.py --write")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
