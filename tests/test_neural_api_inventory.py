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
            [sys.executable, "neural/tools/gen_api_inventory.py", "--check"],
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
            subprocess.run([sys.executable, "neural/tools/gen_api_inventory.py"],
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


if __name__ == "__main__":
    unittest.main()
