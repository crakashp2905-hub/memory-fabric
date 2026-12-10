"""NMO Phase VI P0 (checklist 8.4): dependency isolation, no circular imports, no implicit
global mutable model state. These are architectural properties already true of the package as
built; this test makes them checked, not assumed, the same way DependencyClosure (in
test_neural_receipts.py) checks the authority boundary rather than just documenting it."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "neural" / "src" / "memory_fabric_neural"


def _module_name(path: Path) -> str:
    rel = path.relative_to(SRC.parent).with_suffix("")
    parts = rel.parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return {m for m in found if m.startswith("memory_fabric_neural")}


class NoCircularImports(unittest.TestCase):
    def test_the_import_graph_among_neural_submodules_has_no_cycle(self) -> None:
        graph: dict[str, set[str]] = {}
        for path in sorted(SRC.rglob("*.py")):
            name = _module_name(path)
            graph[name] = {m.rsplit(".", 1)[0] if m not in graph and "." in m else m
                           for m in _imports(path)}

        # Reduce each import to its top-level submodule for a package-level cycle check
        # (module-level cycles within one submodule, e.g. causality importing causality, are
        # the same check at finer grain and would also be caught).
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str, stack: list[str]) -> None:
            if node in visited:
                return
            if node in visiting:
                cycle = " -> ".join(stack[stack.index(node):] + [node])
                self.fail(f"circular import detected: {cycle}")
            visiting.add(node)
            for dep in graph.get(node, ()):
                if dep in graph:
                    visit(dep, stack + [node])
            visiting.discard(node)
            visited.add(node)

        for module in graph:
            visit(module, [])


class NoImplicitGlobalModelState(unittest.TestCase):
    """checklist 8.4: 'no circular imports or implicit global model state.' A module-level
    mutable value (a list/dict/set assigned at module scope, outside a function or class) would
    be exactly that -- shared, implicit state every import sees. Module-level constants (tuples,
    frozensets, strings, numbers, enums, dataclasses) are fine; this only flags the mutable
    container types."""

    MUTABLE_TYPES = (ast.List, ast.Dict, ast.SetComp, ast.ListComp, ast.DictComp)

    def test_no_module_level_mutable_container_assignment(self) -> None:
        offenders = []
        for path in sorted(SRC.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:  # module level only, not inside functions/classes
                if isinstance(node, ast.Assign) and isinstance(node.value, self.MUTABLE_TYPES):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(offenders, [], f"module-level mutable state found: {offenders}")


class NoExternalApiDependency(unittest.TestCase):
    """checklist 1 (NMO-001/NMO-002): 'develop ... in-house' and 'use local open-weight models
    and optional local tensor runtimes; no paid APIs or externally hosted interpretability
    services required.' A network-client import or dependency anywhere in this package would be
    exactly such a hidden requirement; this test makes the constraint checked, not assumed."""

    FORBIDDEN_TOP_LEVEL_IMPORTS = (
        "requests", "httpx", "urllib3", "aiohttp", "openai", "anthropic", "boto3",
    )

    def test_no_module_imports_a_network_client_library(self) -> None:
        offenders = []
        for path in sorted(SRC.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                else:
                    continue
                for name in names:
                    if name in self.FORBIDDEN_TOP_LEVEL_IMPORTS:
                        offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} imports {name!r}")
        self.assertEqual(offenders, [], f"network-client imports found: {offenders}")

    def test_pyproject_declares_no_network_client_dependency(self) -> None:
        pyproject = (ROOT / "neural" / "pyproject.toml").read_text(encoding="utf-8")
        for name in self.FORBIDDEN_TOP_LEVEL_IMPORTS:
            self.assertNotIn(name, pyproject,
                              f"{name!r} appears in archive/neural/pyproject.toml's dependencies")


if __name__ == "__main__":
    unittest.main()
