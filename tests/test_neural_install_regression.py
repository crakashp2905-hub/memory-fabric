"""NMO Phase IX (checklist 11.3, NMO-263): 'verify offline install and upgrade/downgrade
without governance regressions.' A reinstall (standing in for an upgrade/downgrade cycle, since
this package has no prior released version to actually upgrade from) must not change any
governance behavior in the core -- checked by re-running the core's own governance-relevant
tests with memory_fabric_neural freshly reinstalled, not just asserted."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReinstallDoesNotRegressCore(unittest.TestCase):
    def test_reinstalling_neural_in_place_succeeds_and_core_governance_tests_still_pass(self) -> None:
        # "upgrade/downgrade" for a 0.1.0 package with no prior release is exercised here as a
        # reinstall-in-place, which is the operation an upgrade or downgrade actually performs
        # at the package-manager level.
        install = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-e", "neural", "--no-deps", "-q"],
            cwd=ROOT, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(install.returncode, 0, install.stderr)

        governance_tests = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/test_authority.py",
             "tests/test_action_fence_typed.py", "-q"],
            cwd=ROOT, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(governance_tests.returncode, 0, governance_tests.stdout + governance_tests.stderr)


if __name__ == "__main__":
    unittest.main()
