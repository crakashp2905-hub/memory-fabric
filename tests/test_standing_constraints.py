"""The programme's standing constraints, as checks that can fail (CP00-01..08, CP18-01..05).

Each test pins one constraint from the completion checklist to something
executable. A constraint with no check here stays IN_PROGRESS in the ledger.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
SRC = ROOT / "src" / "memorygovfabric"


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


class ZeroDependencyCore(unittest.TestCase):
    def test_the_core_declares_no_runtime_dependencies(self) -> None:
        self.assertEqual(PYPROJECT["project"]["dependencies"], [])

    def test_provider_sdks_and_drivers_are_optional_extras_only(self) -> None:
        extras = PYPROJECT["project"]["optional-dependencies"]
        for name, needle in (("claude", "anthropic"), ("postgres", "psycopg"),
                             ("crypto", "cryptography")):
            self.assertTrue(any(needle in req for req in extras[name]), name)

    def test_the_core_runs_with_every_third_party_import_blocked(self) -> None:
        """Not "nothing was imported here" (an optional driver may be installed) but "it works
        when nothing but the standard library can be imported"."""
        code = (
            "import sys, importlib.abc\n"
            "std = set(sys.stdlib_module_names) | {'memorygovfabric', 'sitecustomize', 'cython_runtime'}\n"
            "class Block(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        top = name.split('.')[0]\n"
            "        if top not in std and not top.startswith('_'):\n"
            "            raise ImportError('blocked third-party import: ' + name)\n"
            "sys.meta_path.insert(0, Block())\n"
            "import memorygovfabric, memorygovfabric.cli\n"
            "f = memorygovfabric.MemoryFabric(':memory:', auto_activate=True)\n"
            "mid = f.remember('a', 'valve 7 is open', tenant_id='t')\n"
            "assert mid in f.state.memories\n"
            "print('ok')")
        out = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT / "src",
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.stdout.strip(), "ok", out.stderr[-600:])

    def test_control_the_blocker_does_block(self) -> None:
        code = ("import sys, importlib.abc\n"
                "class Block(importlib.abc.MetaPathFinder):\n"
                "    def find_spec(self, name, path=None, target=None):\n"
                "        if name.split('.')[0] == 'json': raise ImportError('blocked')\n"
                "sys.meta_path.insert(0, Block())\n"
                "sys.modules.pop('json', None)\n"
                "try:\n    import json\nexcept ImportError:\n    print('blocked')\n")
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "blocked", out.stderr)

    def test_no_core_module_imports_a_paid_provider_sdk_at_top_level(self) -> None:
        paid = {"anthropic", "openai", "cohere", "mistralai", "google"}
        for path in SRC.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:  # module level only: a lazy import inside a function is fine
                found = ({a.name.split(".")[0] for a in node.names} if isinstance(node, ast.Import)
                         else {node.module.split(".")[0]} if isinstance(node, ast.ImportFrom)
                         and node.module and node.level == 0 else set())
                self.assertFalse(found & paid, f"{path.relative_to(ROOT)} imports {found & paid}")

    def test_control_the_scan_does_see_a_top_level_paid_import(self) -> None:
        tree = ast.parse("import anthropic\n")
        self.assertEqual({a.name for a in tree.body[0].names}, {"anthropic"})  # type: ignore[attr-defined]


class ArchivedAndShadowedCode(unittest.TestCase):
    def test_no_product_code_imports_the_archive_research_or_experiments(self) -> None:
        for path in list(SRC.rglob("*.py")):
            if path.name == "_labs_redirect.py":  # forwards old import paths to the labs package
                continue
            found = _imports(path) & {"archive", "research", "experiments", "memeval", "benchmarks"}
            self.assertFalse(found, f"{path.relative_to(ROOT)} imports {found}")

    def test_the_neural_code_is_not_packaged(self) -> None:
        find = PYPROJECT["tool"]["setuptools"]["packages"]["find"]
        self.assertEqual(find["where"], ["src"])
        self.assertTrue(all(p.startswith("memorygovfabric") for p in find["include"]))
        self.assertFalse((ROOT / "src" / "memorygovfabric" / "neural").exists())
        self.assertIn("archive", PYPROJECT["tool"]["ruff"]["extend-exclude"])

    def test_cdm_defaults_to_shadow_and_a_model_actor_to_off(self) -> None:
        from memorygovfabric_labs.outcome_typed.rollout import DEFAULTS, STAGES

        self.assertEqual(DEFAULTS["cdm"], "shadow")
        self.assertEqual(DEFAULTS["model_actor"], "off")
        self.assertLess(STAGES.index(DEFAULTS["cdm"]), STAGES.index("on"))

    def test_cdm_cannot_be_promoted_without_its_evidence(self) -> None:
        from memorygovfabric_labs.outcome_typed.rollout import Rollout, RolloutRefused

        rollout = Rollout()
        self.assertTrue(rollout.advisory("cdm"))
        with self.assertRaises(RolloutRefused):
            rollout.advance("cdm", "canary", set())
        with self.assertRaises(RolloutRefused):
            rollout.advance("cdm", "on", {"a5_promoted", "a6_net_utility_passed", "canary_clean"})
        self.assertTrue(rollout.advisory("cdm"), "a refused promotion changes nothing")


class ChaosIsSandboxOnly(unittest.TestCase):
    def test_a_production_environment_is_refused(self) -> None:
        from memorygovfabric import chaos

        scenario = chaos.builtin("control")
        self.assertIsNotNone(scenario, "chaos exposes no way to build a scenario")
        for environment in ("production", "staging", "", "Sandbox"):
            with self.assertRaises(chaos.ScenarioError) as caught:
                chaos.run(scenario, environment=environment)
            self.assertEqual(caught.exception.code, "not_sandbox")


class LedgerRules(unittest.TestCase):
    def test_the_ledger_statuses_are_exactly_the_allowed_set(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("cl", ROOT / "tools" / "completion_ledger.py")
        assert spec and spec.loader
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        self.assertEqual(set(tool.STATUSES), {
            "NOT_STARTED", "IN_PROGRESS", "DONE", "FAILED", "BLOCKED_RESOURCE",
            "BLOCKED_EXTERNAL", "DEFERRED", "NOT_APPLICABLE"})
        ledger = json.loads((ROOT / "docs/product/completion/ledger.json").read_text("utf-8"))
        self.assertEqual(len(ledger["tasks"]), 175)
        for tid, task in ledger["tasks"].items():
            self.assertIn(task["status"], tool.STATUSES, tid)


if __name__ == "__main__":
    unittest.main()
