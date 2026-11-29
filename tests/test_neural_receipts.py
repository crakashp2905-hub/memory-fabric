"""NMO trust boundary (ADR 0005, checklist 8.3): a mechanistic receipt can only ever carry
authority='none', and memory_fabric_neural never imports any governance mutation path."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from memory_fabric_neural.provenance.receipts import SCHEMA_ID, MechanisticReceipt

ROOT = Path(__file__).resolve().parents[1]


class ReceiptAuthorityIsAlwaysNone(unittest.TestCase):
    def test_default_authority_is_none(self) -> None:
        r = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=0.5)
        self.assertEqual(r.authority, "none")

    def test_constructing_with_any_other_authority_is_rejected(self) -> None:
        for bad in ("elevated", "full", "read-write", "admin"):
            with self.assertRaises(ValueError):
                MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c",
                                   confidence=0.5, authority=bad)

    def test_confidence_outside_unit_interval_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=1.5)

    def test_wrong_schema_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MechanisticReceipt(schema_id="bogus.v0", execution_id="e1", claim="c", confidence=0.5)


class DependencyClosure(unittest.TestCase):
    """Mirrors tests/test_release_guards.py::DependencyClosure for the labs boundary: no module
    under memory_fabric_neural may import an ActionGate/elevate/grant path, so a future NMO
    feature cannot accidentally wire mechanistic evidence into an authority decision."""

    FORBIDDEN_NAMES = {"ActionGate", "elevate", "grant", "authorize"}

    def test_no_neural_module_imports_a_governance_mutation_symbol(self) -> None:
        src = ROOT / "neural" / "src" / "memory_fabric_neural"
        for path in sorted(src.rglob("*.py")):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        self.assertNotIn(alias.name, self.FORBIDDEN_NAMES,
                                          f"{path.relative_to(ROOT)} imports {alias.name}")

    def test_no_mandatory_runtime_dependency_beyond_the_core(self) -> None:
        import tomllib

        project = tomllib.loads((ROOT / "neural" / "pyproject.toml").read_text())["project"]
        self.assertEqual(project["dependencies"], ["memory-fabric==0.19.0"])
        self.assertNotIn("memory-fabric-labs", project["dependencies"])


if __name__ == "__main__":
    unittest.main()
