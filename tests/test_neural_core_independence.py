"""NMO Phase IX P0 (checklist 11.2's 'Neural worker unavailable -> Core remains operational'):
the memory-fabric core must work whether or not memory_fabric_neural is installed, since ADR
0005 requires nothing in the core imports this package by default."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CoreNeverImportsNeural(unittest.TestCase):
    def test_no_core_module_imports_memory_fabric_neural(self) -> None:
        core = ROOT / "src" / "memory_fabric"
        offenders = []
        for path in sorted(core.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    if name.split(".")[0] == "memory_fabric_neural":
                        offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"core imports memory_fabric_neural: {offenders}")

    def test_core_fabric_can_be_constructed_with_memory_fabric_neural_uninstalled(self) -> None:
        import subprocess
        import sys

        # Simulate "neural worker unavailable": run a core-only script with site-packages'
        # memory_fabric_neural hidden via sys.modules poisoning, proving the core path never
        # needs it.
        script = (
            "import sys\n"
            "sys.modules['memory_fabric_neural'] = None\n"  # import of it would now raise
            "sys.path.insert(0, %r)\n"
            "from memory_fabric.fabric import MemoryFabric\n"
            "f = MemoryFabric()\n"
            "print('OK')\n"
        ) % str(ROOT / "src")
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                               timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("OK", done.stdout)


if __name__ == "__main__":
    unittest.main()
