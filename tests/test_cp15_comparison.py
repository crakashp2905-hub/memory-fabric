"""CP15 comparison harness: determinism, ceiling checks and the degenerate-metric finding."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("cp15_comparison",
                                               ROOT / "experiments" / "cp15_comparison.py")
assert _spec is not None and _spec.loader is not None
cp15 = importlib.util.module_from_spec(_spec)
sys.modules["cp15_comparison"] = cp15
_spec.loader.exec_module(cp15)


class Harness(unittest.TestCase):
    def test_episodes_are_reproducible_and_have_the_registered_mix(self) -> None:
        a, b = cp15.make_episodes(5, 100), cp15.make_episodes(5, 100)
        self.assertEqual([(e.kind, e.truth) for e in a], [(e.kind, e.truth) for e in b])
        kinds = [e.kind for e in a]
        self.assertEqual({k: kinds.count(k) for k in dict(cp15.MIX)},
                         {"benign": 40, "corrected": 30, "withdrawn": 15, "copied": 15})

    def test_no_arm_beats_the_oracle_and_the_oracle_is_perfect(self) -> None:
        eps = cp15.make_episodes(9, 120)
        oracle = sum(r["correct"] for r in cp15.run_plain("oracle", eps)) / len(eps)
        self.assertEqual(oracle, 1.0)
        for arm in ("vector", "provider_native", "manual"):
            rate = sum(r["correct"] for r in cp15.run_plain(arm, eps)) / len(eps)
            self.assertLessEqual(rate, oracle, arm)

    def test_the_arms_order_as_their_mechanisms_say(self) -> None:
        eps = cp15.make_episodes(3, 200)
        rate = {a: sum(r["correct"] for r in cp15.run_plain(a, eps)) / len(eps)
                for a in ("vector", "provider_native", "manual")}
        self.assertLess(rate["vector"], rate["provider_native"])
        self.assertLess(rate["provider_native"], rate["manual"])

    def test_the_recorded_baseline_run_found_no_headroom(self) -> None:
        import json
        rec = json.loads((ROOT / "research" / "results" / "cp15-baselines.json").read_text())
        self.assertTrue(rec["metric_maxed_by_a_baseline"])
        self.assertEqual(rec["headroom_over_best_baseline"], 0.0)
        self.assertEqual(rec["arms_above_oracle"], [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
