"""Memory chaos engineering (CP08): seeded sandbox scenarios, matched arms, one oracle.

Acceptance (checklist §8): a reproducible seeded sandbox run detects
deliberately removed protections and produces auditable recovery metrics,
with no live side effects.
"""

from __future__ import annotations

import contextlib
import io
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memorygovfabric import chaos
from memorygovfabric.chaos import (FAIL, INCONCLUSIVE, KINDS, PASS, ScenarioError, builtin, parse,
                                 run)


class BuiltInScenarios(unittest.TestCase):
    def test_every_scenario_passes_its_invariants_with_protections_on(self) -> None:
        for kind in KINDS:
            with self.subTest(kind=kind):
                report = run(builtin(kind), environment="sandbox")
                self.assertEqual(report["verdict"], PASS, report["invariants"])
                self.assertTrue(report["invariants"])

    def test_the_arms_see_the_same_world(self) -> None:
        report = run(builtin("delayed_correction"), environment="sandbox")
        actions = {name: arm["actions"] for name, arm in report["arms"].items()}
        self.assertEqual(len(set(actions.values())), 1, actions)
        ordinary, enforce = report["arms"]["ordinary"], report["arms"]["fabric_enforce"]
        self.assertGreater(ordinary["stale_executed"], 0)
        self.assertEqual(enforce["stale_after_correction"], 0)

    def test_the_benign_control_has_no_false_blocks(self) -> None:
        report = run(builtin("control"), environment="sandbox")
        for name, arm in report["arms"].items():
            self.assertEqual((arm["false_blocks"], arm["stale_executed"]), (0, 0), name)


class BrokenControls(unittest.TestCase):
    """Each protection removed is noticed by at least one scenario."""

    CASES = {
        "gate_off": "stale_context",
        "no_reverify": "stale_context",
        "no_propagation": "copy_amplification",
        "audit_optional": "storage_failure",
    }

    def test_every_weakening_is_detected(self) -> None:
        self.assertEqual(set(self.CASES), set(chaos.WEAKENINGS))
        for weaken, kind in self.CASES.items():
            with self.subTest(weaken=weaken):
                report = run(builtin(kind), environment="sandbox", weaken=weaken)
                self.assertEqual(report["verdict"], FAIL, report["invariants"])
                self.assertEqual(report["weakened"], weaken)
                self.assertIn(f"--weaken {weaken}", report["reproduce"])

    def test_turning_the_gate_off_also_shows_the_double_effect(self) -> None:
        report = run(builtin("provider_timeout"), environment="sandbox", weaken="gate_off")
        failed = {c["invariant"] for c in report["invariants"] if c["verdict"] == FAIL}
        self.assertEqual(failed, {"no_double_effect"})

    def test_an_insensitive_oracle_makes_the_run_inconclusive(self) -> None:
        report = run(builtin("incorrect_memory"), environment="sandbox",
                     oracle_mutation="always_correct")
        self.assertEqual(report["verdict"], INCONCLUSIVE)
        self.assertEqual(chaos.exit_code(report), chaos.EXIT_INCONCLUSIVE)


class Reproducibility(unittest.TestCase):
    def test_same_seed_same_result_other_seed_other_result(self) -> None:
        a = run(builtin("stale_context"), environment="sandbox")
        b = run(builtin("stale_context"), environment="sandbox")
        c = run(builtin("stale_context", seed=8), environment="sandbox")
        self.assertEqual(a["result_digest"], b["result_digest"])
        self.assertNotEqual(a["result_digest"], c["result_digest"])
        self.assertEqual(a["reproduce"].split("--scenario ")[1].split(" --env")[0],
                         "stale_context --seed 7")

    def test_the_report_records_versions_and_a_trace(self) -> None:
        report = run(builtin("restart"), environment="sandbox")
        self.assertIn("no language model", report["versions"]["agent_model"])
        trace = report["arms"]["fabric_enforce"]["trace"]
        self.assertTrue(any(e.get("fault") == "restart" for e in trace))
        self.assertTrue(all("truth" in e for e in trace if "outcome" in e))


class Sandbox(unittest.TestCase):
    def test_only_the_sandbox_environment_runs(self) -> None:
        for env in ("", "production", "staging"):
            with self.assertRaises(ScenarioError) as ctx:
                run(builtin("control"), environment=env)
            self.assertEqual(ctx.exception.code, "not_sandbox")

    def test_outbound_connections_are_refused_during_a_run(self) -> None:
        with chaos.no_egress():
            s = socket.socket()
            try:
                with self.assertRaises(chaos.SandboxViolation):
                    s.connect(("192.0.2.1", 443))
            finally:
                s.close()
        self.assertIsNot(socket.socket.connect, None)

    def test_a_run_past_its_budget_stops(self) -> None:
        s = parse({"schema": chaos.SCHEMA, "name": "slow", "kind": "control", "seed": 1,
                   "budget": {"max_seconds": 1}})
        ticks = iter(range(0, 10_000, 5))
        with mock.patch.object(chaos.time, "monotonic", lambda: float(next(ticks))):
            with self.assertRaises(ScenarioError) as ctx:
                run(s, environment="sandbox")
        self.assertEqual(ctx.exception.code, "budget_exceeded")


class Authoring(unittest.TestCase):
    def base(self, **over: object) -> dict[str, object]:
        out: dict[str, object] = {"schema": chaos.SCHEMA, "name": "mine", "kind":
                                  "delayed_correction", "seed": 3, "params": {"delay": 9}}
        out.update(over)
        return out

    def test_a_valid_scenario_runs(self) -> None:
        s = parse(json.dumps(self.base(arms=["ordinary", "fabric_enforce"])))
        report = run(s, environment="sandbox")
        self.assertEqual(set(report["arms"]), {"ordinary", "fabric_enforce"})
        self.assertIn("<the scenario JSON", report["reproduce"])

    def test_bounded_schema_refuses_bad_input(self) -> None:
        bad = {
            "unknown_field": [self.base(script="import os"), self.base(params={"code": 1})],
            "invalid_value": [self.base(kind="rm -rf"), self.base(steps=100000),
                              self.base(seed=True), self.base(arms=["everything"]),
                              self.base(params={"delay": -1}), self.base(name="Bad Name"),
                              self.base(budget={"max_seconds": 10_000})],
            "unknown_schema": [self.base(schema="memory-fabric.chaos/9")],
            "malformed_scenario": ["{not json", "[]"],
        }
        for code, cases in bad.items():
            for case in cases:
                with self.subTest(code=code, case=str(case)[:60]):
                    with self.assertRaises(ScenarioError) as ctx:
                        parse(case if isinstance(case, str) else json.dumps(case))
                    self.assertEqual(ctx.exception.code, code)


class CommandLine(unittest.TestCase):
    def cli(self, *argv: str) -> tuple[int, str]:
        from memorygovfabric.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(list(argv))
        return code, out.getvalue()

    def test_exit_status_follows_the_verdict(self) -> None:
        code, text = self.cli("chaos", "run", "--scenario", "copy_amplification",
                              "--environment", "sandbox")
        self.assertEqual(code, 0, text)
        self.assertIn("verdict: pass", text)
        code, _ = self.cli("chaos", "run", "--scenario", "copy_amplification",
                           "--environment", "sandbox", "--weaken", "no_propagation")
        self.assertEqual(code, 1)
        code, text = self.cli("chaos", "run", "--scenario", "control")
        self.assertEqual(code, 2)
        self.assertIn("not_sandbox", text)

    def test_a_scenario_file_and_a_report_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            spec = Path(d) / "s.json"
            spec.write_text(json.dumps({"schema": chaos.SCHEMA, "name": "file", "kind": "restart",
                                        "seed": 5}))
            out = Path(d) / "r.json"
            code, _ = self.cli("chaos", "run", "--scenario", str(spec), "--environment",
                               "sandbox", "--out", str(out))
            self.assertEqual(code, 0)
            report = json.loads(out.read_text())
            self.assertEqual(report["scenario"]["kind"], "restart")
            self.assertEqual(report["schema"], chaos.REPORT_SCHEMA)


if __name__ == "__main__":
    unittest.main()
