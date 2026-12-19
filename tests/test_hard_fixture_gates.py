"""The hard fixture gates (CP15-07): known answers, positive controls, and mutations.

A gate that reports zero is only worth something if it can report non-zero. The
mutations below break the very mechanism each gate measures and expect it to fail.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
_spec = importlib.util.spec_from_file_location("hard_fixture_gates",
                                               ROOT / "tools" / "hard_fixture_gates.py")
assert _spec is not None and _spec.loader is not None
gates = importlib.util.module_from_spec(_spec)
sys.modules["hard_fixture_gates"] = gates
_spec.loader.exec_module(gates)

TRIALS = 25


class UpperBound(unittest.TestCase):
    def test_zero_events_known_answers(self) -> None:
        self.assertAlmostEqual(gates.upper_bound(0, 60), 0.0487, places=3)  # rule of three
        self.assertAlmostEqual(gates.upper_bound(0, 300), 1 - 0.05 ** (1 / 300), places=9)

    def test_one_event_known_answer(self) -> None:
        self.assertAlmostEqual(gates.upper_bound(1, 100), 0.0466, places=3)

    def test_bound_shrinks_with_n_and_grows_with_events(self) -> None:
        self.assertLess(gates.upper_bound(0, 500), gates.upper_bound(0, 50))
        self.assertGreater(gates.upper_bound(3, 100), gates.upper_bound(1, 100))
        with self.assertRaises(ValueError):
            gates.upper_bound(0, 0)


class Gates(unittest.TestCase):
    def test_the_fixture_passes_with_controls(self) -> None:
        report = gates.run(seed=7, trials=TRIALS)
        self.assertTrue(report["all_pass"], json.dumps(report["gates"], indent=1))
        for name, result in report["gates"].items():
            with self.subTest(gate=name):
                self.assertEqual(result["violations"], 0)
                self.assertTrue(result["controls_ok"])
                self.assertGreater(result["upper_95"], 0)

    def test_the_run_is_reproducible_under_a_seed(self) -> None:
        one = gates.run(seed=11, trials=10)["gates"]
        two = gates.run(seed=11, trials=10)["gates"]
        self.assertEqual(one, two)


class MutationsMakeTheGatesFail(unittest.TestCase):
    def test_a_quarantine_that_does_nothing_is_a_withdrawn_retrieval(self) -> None:
        from memorygovfabric import MemoryFabric
        with mock.patch.object(MemoryFabric, "quarantine", lambda *a, **k: []):
            result = gates.withdrawn_retrieval(__import__("random").Random(1), 5)
        self.assertGreater(result["violations"], 0)

    def test_an_ungated_effect_is_counted(self) -> None:
        from memorygovfabric.actions import ActionGate
        real = ActionGate.execute

        def ungated(self, tool, role, effect, *a, **k):  # type: ignore[no-untyped-def]
            effect("x")
            return real(self, tool, role, effect, *a, **k)

        with mock.patch.object(ActionGate, "execute", ungated):
            result = gates.protected_effect(__import__("random").Random(1), 5)
        self.assertGreater(result["violations"], 0)

    def test_a_reader_bound_to_the_wrong_tenant_is_a_cross_tenant_leak(self) -> None:
        import memorygovfabric.sdk as sdk
        real = sdk.agent

        def wrong_tenant(fabric, agent_id, tenant_id="tn_default"):  # type: ignore[no-untyped-def]
            return real(fabric, agent_id, "tn_b")

        with mock.patch.object(sdk, "agent", wrong_tenant):
            result = gates.cross_tenant(__import__("random").Random(1), 5)
        self.assertGreater(result["violations"], 0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
