"""NMO checklist 11.3 (NMO-253): a frozen public-surface snapshot, mirroring this repository's
own tools/gen_reference.py / docs/API_INVENTORY.json pattern for the core package. Generated,
so a signature change to a public symbol fails CI until the snapshot is regenerated."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class NeuralApiInventory(unittest.TestCase):
    def test_generated_inventory_is_current(self) -> None:
        done = subprocess.run(
            [sys.executable, "archive/neural/tools/gen_api_inventory.py", "--check"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_inventory_has_unique_symbols_and_an_experimental_policy(self) -> None:
        inventory = json.loads((ROOT / "docs/NMO_API_INVENTORY.json").read_text(encoding="utf-8"))
        self.assertEqual(inventory["schema"], "memory-fabric-neural-public-api/1")
        self.assertIn("experimental", inventory["compatibility_policy"])
        symbols = inventory["symbols"]
        names = [entry["symbol"] for entry in symbols]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(symbols)

    def test_generation_is_deterministic_across_runs(self) -> None:
        import hashlib

        def _run_and_hash() -> str:
            subprocess.run([sys.executable, "archive/neural/tools/gen_api_inventory.py"],
                            cwd=ROOT, check=True, capture_output=True)
            return hashlib.sha256(
                (ROOT / "docs/NMO_API_INVENTORY.json").read_bytes()
            ).hexdigest()

        first = _run_and_hash()
        second = _run_and_hash()
        self.assertEqual(first, second)

    def test_symbols_are_grouped_by_module_in_sorted_order(self) -> None:
        """A real CI failure (pass 17) traced to this: pkgutil.walk_packages() does not
        guarantee a stable module order -- it follows whatever order the filesystem happens to
        hand back, which differed between this session's container and the CI runner even for
        an identical source tree, so a snapshot generated in one came back "stale" in the
        other. Asserting the module order is sorted here means that bug class fails fast and
        locally, not three CI jobs later."""
        inventory = json.loads((ROOT / "docs/NMO_API_INVENTORY.json").read_text(encoding="utf-8"))
        modules_in_order = []
        for entry in inventory["symbols"]:
            if not modules_in_order or modules_in_order[-1] != entry["module"]:
                modules_in_order.append(entry["module"])
        self.assertEqual(modules_in_order, sorted(modules_in_order))

    def test_enum_classes_report_members_not_a_python_version_dependent_constructor(self) -> None:
        """A second real CI failure (pass 21): inspect.signature() on an Enum class resolves to
        EnumMeta.__call__/__new__, whose own signature changed between Python 3.11 and 3.12 --
        unrelated to anything in this package's own code, but enough to make a snapshot
        generated on one Python version look "stale" on another. Reproduced locally across
        3.11/3.12/3.13 venvs and fixed by reporting an Enum's member names instead of its
        constructor signature, which is both version-independent and more meaningful."""
        inventory = json.loads((ROOT / "docs/NMO_API_INVENTORY.json").read_text(encoding="utf-8"))
        found_an_enum = False
        for entry in inventory["symbols"]:
            if entry["kind"] == "class" and entry["signature"].startswith("Enum members:"):
                found_an_enum = True
                self.assertNotIn("EnumType", entry["signature"])
                self.assertNotIn("boundary", entry["signature"])
        self.assertTrue(found_an_enum, "expected at least one Enum class in the inventory")


if __name__ == "__main__":
    unittest.main()
