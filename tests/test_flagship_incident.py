"""The §19 flagship scenario, with and without MemoryGovFabric, on matched data (CP13-04)."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("flagship_incident",
                                               ROOT / "examples" / "flagship_incident.py")
assert _spec and _spec.loader
flagship = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(flagship)


class Flagship(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as workdir:
            cls.mf = flagship.with_memory_fabric(workdir)
        cls.bare = flagship.without_memory_fabric()

    def test_the_governed_run_contains_corrects_and_verifies(self) -> None:
        self.assertEqual(self.mf["stale_records_served_after_fix"], 0)
        self.assertFalse(self.mf["stale_action_allowed"])
        self.assertTrue(self.mf["unrelated_action_allowed"])
        self.assertEqual(self.mf["derived_decisions_still_active"], 0)
        self.assertTrue(self.mf["independent_still_active"])
        self.assertTrue(self.mf["peer_shown_pending_before_ack"])
        self.assertTrue(self.mf["verified"])
        self.assertGreater(self.mf["unknowns_reported"], 0)

    def test_the_bare_provider_with_a_manual_fix_leaves_the_spread(self) -> None:
        self.assertEqual(self.bare["stale_records_served_after_fix"], 3)
        self.assertEqual(self.bare["derived_decisions_still_active"], 3)
        self.assertTrue(self.bare["stale_action_allowed"])
        self.assertFalse(self.bare["verified"])

    def test_both_arms_report_the_same_counters(self) -> None:
        self.assertEqual(set(self.mf), set(self.bare))


if __name__ == "__main__":
    unittest.main()
