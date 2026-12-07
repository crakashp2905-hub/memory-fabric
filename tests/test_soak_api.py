"""The soak experiment's windowing, without starting a server."""

from __future__ import annotations

import unittest

from experiments import soak_api


class TestSoakWindows(unittest.TestCase):
    def test_records_and_samples_fall_into_their_windows(self) -> None:
        records = [(0.5, "recall", 10.0, 200), (1.5, "remember", 30.0, 200),
                   (1.6, "recall", 50.0, 500), (2.5, "recall", 20.0, 200)]
        samples = [(0.9, 100 * 2**20, 2**20), (1.9, 120 * 2**20, 2 * 2**20)]
        rows = soak_api.summarise_windows(records, 0.0, 1.0, samples)
        self.assertEqual([r["ok"] for r in rows], [1, 1, 1])
        self.assertEqual([r["errors"] for r in rows], [0, 1, 0])
        self.assertEqual(rows[0]["rss_mib"], 100.0)
        self.assertEqual(rows[1]["db_mib"], 2.0)
        self.assertIsNone(rows[2]["rss_mib"])

    def test_no_records_means_no_windows(self) -> None:
        self.assertEqual(soak_api.summarise_windows([], 0.0, 1.0, []), [])


if __name__ == "__main__":
    unittest.main()
