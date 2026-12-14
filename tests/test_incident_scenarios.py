"""The incident scenario set (CP05-13): invariants that must hold on every family."""

from __future__ import annotations

import unittest

from benchmarks.incident_scenarios import FAMILIES, run_one


class ScenarioSet(unittest.TestCase):
    def test_every_family_closes_without_missed_blocks(self) -> None:
        for family in FAMILIES:
            with self.subTest(family=family):
                row = run_one(family, 11)
                self.assertTrue(row["closed"], row)
                self.assertEqual(row["unresolved_at_close"], 0)
                self.assertEqual(row["missed_blocks"], 0)
                if row["correction_completeness"] is not None:
                    self.assertEqual(row["correction_completeness"], 1.0)
                # Every refused valid action names why.
                self.assertEqual(sum(row["affected_valid_action_reasons"].values()) > 0,
                                 row["affected_valid_actions"] > 0)

    def test_an_offline_peer_holds_verification_until_delivery(self) -> None:
        row = run_one("offline_peer", 12)
        self.assertGreater(row["unresolved_at_first_verify"], 0)
        self.assertEqual(row["unresolved_at_close"], 0)

    def test_chain_and_fanout_block_nothing_that_keeps_support(self) -> None:
        for family in ("chain", "fanout", "offline_peer", "multi_author"):
            with self.subTest(family=family):
                row = run_one(family, 13)
                self.assertEqual(row["false_blocks"], 0)
                self.assertEqual(row["affected_valid_actions"], 0)


if __name__ == "__main__":
    unittest.main()
