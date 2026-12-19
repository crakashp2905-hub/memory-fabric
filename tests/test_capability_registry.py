"""The capability registry names only things that exist, and its status matches the code's tier.

`product/capabilities.json` is what the docs and the dashboard's status
badges say the product does. A capability listed as available must point at
modules and tests that exist, at module tiers that are stable or beta, and
at SDK, CLI, MCP and dashboard surfaces that resolve. Planned capabilities
must not claim code. The generated page must be current.
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "product" / "capabilities.json").read_text(encoding="utf-8"))
# Subcommands registered by their own modules (`add_parsers`) count too.
CLI = "\n".join((ROOT / "src" / "memorygovfabric" / rel).read_text(encoding="utf-8") for rel in (
    "cli.py", "scanner/cli.py", "incidents_cli.py", "gateway/cli.py",
    "policy_cli.py", "chaos_cli.py", "time_machine_cli.py", "memory_prs_cli.py",
    "passport_cli.py"))
MCP = (ROOT / "src" / "memorygovfabric" / "adapters" / "mcp.py").read_text(encoding="utf-8")
SERVER = (ROOT / "src" / "memorygovfabric" / "observability" / "server.py").read_text(encoding="utf-8")


def _resolve_sdk(name: str) -> object:
    owner, _, attr = name.rpartition(".")
    if owner == "MemoryFabric":
        from memorygovfabric import MemoryFabric
        return getattr(MemoryFabric, attr)
    return getattr(importlib.import_module(f"memorygovfabric.{owner}"), attr)


class Registry(unittest.TestCase):
    def test_ids_are_unique_and_statuses_known(self) -> None:
        ids = [c["id"] for c in DATA["capabilities"]]
        self.assertEqual(len(ids), len(set(ids)))
        for c in DATA["capabilities"]:
            self.assertIn(c["status"], DATA["statuses"], c["id"])

    def test_available_capabilities_point_at_real_code_and_tests(self) -> None:
        for c in DATA["capabilities"]:
            if c["status"] not in ("available", "experimental"):
                continue
            with self.subTest(capability=c["id"]):
                self.assertTrue(c["modules"] and c["tests"], "needs code and tests")
                for path in c["modules"] + c["tests"]:
                    self.assertTrue((ROOT / path).exists(), path)
                for module in c["modules"]:
                    if not module.startswith("memorygovfabric/"):
                        continue
                    text = (ROOT / module).read_text(encoding="utf-8")
                    tier = re.search(r'__stability__ = "(\w+)"', text)
                    if tier and c["status"] == "available":
                        self.assertIn(tier.group(1), ("stable", "beta"), module)

    def test_planned_and_unsupported_claim_no_code(self) -> None:
        for c in DATA["capabilities"]:
            if c["status"] in ("planned", "unsupported"):
                self.assertEqual((c["modules"], c["tests"]), ([], []), c["id"])
                self.assertFalse(any(c["surfaces"].values()), c["id"])

    def test_surfaces_resolve(self) -> None:
        for c in DATA["capabilities"]:
            s = c["surfaces"]
            with self.subTest(capability=c["id"]):
                if s.get("sdk"):
                    self.assertIsNotNone(_resolve_sdk(s["sdk"]))
                if s.get("cli"):
                    name = s["cli"].replace("-", "_")
                    self.assertIn(f"def cmd_{name.split()[0]}(", CLI)
                if s.get("mcp"):
                    self.assertIn(f'"name": "{s["mcp"]}"', MCP)
                if s.get("dashboard"):
                    head = s["dashboard"].split("/")[0]
                    self.assertIn(f'"{head}"', SERVER)

    def test_product_views_show_their_registered_limits(self) -> None:
        html = (ROOT / "src" / "memorygovfabric" / "observability" / "static" /
                "dashboard.html").read_text(encoding="utf-8")
        by_id = {c["id"]: c for c in DATA["capabilities"]}
        slots = re.findall(r'<section id="tab-([a-z-]+)".*?</section>', html, flags=re.S)
        placed = dict(re.findall(
            r'<section id="tab-([a-z-]+)"(?:(?!</section>).)*?data-capability="([a-z_.]+)"',
            html, flags=re.S))
        for tab, cap in (("scan", "health.scan.readonly"), ("blast", "incident.blast_radius"),
                         ("incidents", "incident.lifecycle"), ("gateway", "gateway.provider")):
            with self.subTest(tab=tab):
                self.assertIn(tab, slots)
                self.assertEqual(placed.get(tab), cap)
                self.assertTrue(by_id[cap]["limitations"])
        self.assertIn("fillLimits($(\"tab-\" + name))", html)

    def test_the_generated_page_is_current(self) -> None:
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_capabilities.py"),
                               "--check"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
