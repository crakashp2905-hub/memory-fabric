"""The incident scenario set (CP05-13): every scenario closes, none withdraws independent records,
and the false-block count can fail (a mutation that over-contains is seen)."""

from __future__ import annotations

import importlib.util
import json
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("cp05_incident_scenarios",
                                               ROOT / "experiments" / "cp05_incident_scenarios.py")
assert _spec is not None and _spec.loader is not None
scen = importlib.util.module_from_spec(_spec)
sys.modules["cp05_incident_scenarios"] = scen
_spec.loader.exec_module(scen)


class ScenarioSet(unittest.TestCase):
    def test_every_scenario_reaches_closed_with_nothing_unresolved(self) -> None:
        rng = random.Random(5)
        rows = [scen.run_one(random.Random(rng.random())) for _ in range(8)]
        for row in rows:
            self.assertTrue(row["closed"], row)
            self.assertEqual(row["unresolved_at_end"], 0, row)
            self.assertEqual(row["independent_withdrawn"], 0, row)
            self.assertEqual(row["correction_completeness"], 1.0, row)
            self.assertTrue(row["stale_action_refused"], row)
            self.assertTrue(row["valid_action_allowed"], row)

    def test_the_summary_counts_what_the_rows_hold(self) -> None:
        rng = random.Random(6)
        rows = [scen.run_one(random.Random(rng.random())) for _ in range(5)]
        s = scen.summarise(rows)
        self.assertEqual(s["scenarios"], 5)
        self.assertEqual(s["closed"], sum(r["closed"] for r in rows))

    def test_a_containment_that_overreaches_is_counted_as_a_false_block(self) -> None:
        from memorygovfabric.incidents import IncidentLedger
        real = IncidentLedger.contain

        def overreach(self, *a, **k):  # type: ignore[no-untyped-def]
            out = real(self, *a, **k)
            for m in list(self.fabric.state.memories.values()):
                if m.content.startswith("Refunds over 500 need a manager"):
                    self.fabric.quarantine(m.id, reason="overreach", actor="mutation")
            return out

        with mock.patch.object(IncidentLedger, "contain", overreach):
            row = scen.run_one(random.Random(1))
        self.assertGreater(row["independent_withdrawn"], 0)

    def test_the_recorded_run_matches_its_claims(self) -> None:
        rec = json.loads((ROOT / "research" / "results" / "cp05-incident-scenarios.json").read_text())
        s = rec["summary"]
        self.assertEqual(s["scenarios"], len(rec["rows"]))
        self.assertEqual(s["closed"], s["scenarios"])
        self.assertEqual(s["independent_withdrawn_total"], 0)
        self.assertEqual(s["stale_actions_refused"], s["scenarios"])
        self.assertEqual(s["valid_actions_allowed"], s["scenarios"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
