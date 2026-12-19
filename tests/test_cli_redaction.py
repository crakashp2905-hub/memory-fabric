"""The review commands never print or write the secret they are reviewing.

CodeQL flags `show`, `incident` (including the file `--record` writes) and
`lifecycle` as clear-text logging/storage of secrets, because their output is
built from values named after secrets (`secret_values`, `readable_secrets`).
What reaches the sink is the scrubbed text and the *kind* of secret, never the
value. `test_observability.TestSecretsAreNotDisplayed` holds that for the read
model; this holds it at the CLI, where the alerts point, so that dismissing
them as false positives rests on a test rather than on a reading of the code.
"""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

from memorygovfabric import LifecycleState, MemoryFabric
from memorygovfabric.cli import main

# Synthetic credentials in the detectors' formats; none of them is real.
SECRETS = {
    "aws_access_key": "AKIAIOSFODNN7EXAMPLE",
    "github_token": "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
}


class ReviewCommandsRedact(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = os.path.join(tmp.name, "store.db")
        with MemoryFabric(self.db) as fabric:
            self.ids = {kind: fabric.remember("agent-a", f"To deploy, use {value} on prod.",
                                              scope="team")
                        for kind, value in SECRETS.items()}
            for mid in self.ids.values():
                self.assertIs(fabric.state.memories[mid].lifecycle_state,
                              LifecycleState.QUARANTINED)

    def cli(self, *args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            main(["--db", self.db, *args])
        return out.getvalue()

    def assert_no_secret(self, text: str, where: str) -> None:
        for kind, value in SECRETS.items():
            self.assertNotIn(value, text, f"{kind} leaked by {where}")

    def test_show_and_incident_print_the_kind_not_the_value(self) -> None:
        for kind, mid in self.ids.items():
            for args in (("show", mid), ("--json", "show", mid), ("incident", mid),
                         ("--json", "incident", mid), ("incident", mid, "--verify")):
                with self.subTest(kind=kind, command=args):
                    out = self.cli(*args)
                    self.assert_no_secret(out, " ".join(args))
            self.assertIn(kind, self.cli("show", mid))
            self.assertIn(f"REDACTED:{kind}", self.cli("incident", mid))

    def test_the_incident_record_file_is_redacted(self) -> None:
        for kind, mid in self.ids.items():
            for suffix in (".md", ".json"):
                with self.subTest(kind=kind, format=suffix):
                    path = self.dir / f"record-{kind}{suffix}"
                    self.assert_no_secret(self.cli("incident", mid, "--record", str(path)),
                                          "incident --record")
                    written = path.read_text(encoding="utf-8")
                    self.assert_no_secret(written, f"the {suffix} incident record")
                    self.assertIn(f"REDACTED:{kind}", written)

    def test_contain_and_lifecycle_never_print_the_value(self) -> None:
        mid = self.ids["aws_access_key"]
        self.assert_no_secret(self.cli("incident", mid, "--contain", "--reason", "leaked key",
                                       "--actor", "reviewer"), "incident --contain")
        for args in (("incident",), ("lifecycle",), ("--json", "lifecycle")):
            with self.subTest(command=args):
                out = self.cli(*args)
                self.assert_no_secret(out, " ".join(args))
        self.assertIn(mid, self.cli("lifecycle"))  # still listed for erasure, by id

    def test_the_store_keeps_the_value(self) -> None:
        """Redaction is display-only: the record itself is not rewritten."""
        with MemoryFabric(self.db) as fabric:
            for kind, mid in self.ids.items():
                self.assertIn(SECRETS[kind], fabric.get(mid).content)


if __name__ == "__main__":
    unittest.main()
