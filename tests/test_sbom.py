"""The SBOM and provenance in the release bundle (tools/sbom.py, checklist CP14-09)."""

from __future__ import annotations

import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import sbom  # noqa: E402


class Sbom(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bom = sbom.sbom(timestamp="2026-01-01T00:00:00Z")
        cls.lock = {sbom._norm(p["name"]): p
                    for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
        cls.project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]

    def test_the_core_has_no_required_component(self) -> None:
        self.assertEqual(self.project["dependencies"], [])
        self.assertEqual([c["name"] for c in self.bom["components"] if c["scope"] != "optional"], [])

    def test_versions_are_resolved_from_the_lock(self) -> None:
        for component in self.bom["components"]:
            locked = self.lock[component["name"]]
            self.assertEqual(component["version"], locked["version"])
            self.assertEqual(component["purl"], f"pkg:pypi/{component['name']}@{locked['version']}")
            sdist = (locked.get("sdist") or {}).get("hash", "")
            if sdist:
                self.assertEqual(component["hashes"][0]["content"], sdist.split(":", 1)[1])

    def test_every_direct_extra_dependency_is_listed_under_its_extra(self) -> None:
        extras = {c["name"]: {p["value"] for p in c["properties"] if p["name"] == "memorygovfabric:extra"}
                  for c in self.bom["components"]}
        root = self.lock[sbom._norm(self.project["name"])]
        for extra, deps in root["optional-dependencies"].items():
            if extra == "test":
                continue
            for dep in deps:
                self.assertIn(extra, extras[sbom._norm(dep["name"])], (extra, dep["name"]))

    def test_transitive_dependencies_are_included(self) -> None:
        # cryptography needs cffi; the crypto extra must therefore carry cffi.
        names = {c["name"]: c for c in self.bom["components"]}
        self.assertIn("cffi", names)
        self.assertIn("crypto", {p["value"] for p in names["cffi"]["properties"]})

    def test_test_tooling_is_not_shipped(self) -> None:
        names = {c["name"] for c in self.bom["components"]}
        self.assertNotIn("pytest", names)

    def test_a_stale_lock_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stale = Path(tmp) / "pyproject.toml"
            stale.write_text((ROOT / "pyproject.toml").read_text().replace(
                f'version = "{self.project["version"]}"', 'version = "0.0.1"', 1))
            with self.assertRaises(SystemExit):
                sbom.sbom(pyproject=stale)

    def test_provenance_names_the_wheel_by_digest_and_is_marked_unsigned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wheel = Path(tmp) / "memorygovfabric-0-py3-none-any.whl"
            wheel.write_bytes(b"not really a wheel")
            statement = sbom.provenance([wheel], command="x", commit="a" * 40, dirty=False,
                                        started="2026-01-01T00:00:00Z")
        self.assertEqual(statement["subject"][0]["digest"]["sha256"],
                         sbom.hashlib.sha256(b"not really a wheel").hexdigest())
        meta = statement["predicate"]["runDetails"]["metadata"]
        self.assertIs(meta["memorygovfabric:signed"], False)
        self.assertEqual(statement["predicate"]["buildDefinition"]["resolvedDependencies"][0]
                         ["digest"]["gitCommit"], "a" * 40)
        json.dumps(statement)


if __name__ == "__main__":
    unittest.main()
