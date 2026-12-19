"""docs/ONBOARDING.md runs, command by command, exactly as written."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from memorygovfabric.cli import main

DOC = Path(__file__).resolve().parents[1] / "docs" / "ONBOARDING.md"
EXPECTED_EXIT = {"scan": 1}
"""The scan finds problems in the export, so it exits 1; every other step exits 0."""


def page() -> str:
    return DOC.read_text(encoding="utf-8")


def doc_files() -> dict[str, str]:
    """Files the page shows, each a fenced block after a `<!-- file: NAME -->` marker."""
    found = re.findall(r"<!-- file: (\S+) -->\n```\w*\n(.*?)```", page(), re.S)
    return dict(found)


def doc_commands() -> list[str]:
    commands: list[str] = []
    inside = False
    for line in page().splitlines():
        if line.startswith("```"):
            inside = line.strip() == "```console"
            continue
        if inside and line.startswith("$ memorygovfabric "):
            commands.append(line[len("$ memorygovfabric "):])
    return commands


def run(argv: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(argv)
    return code, out.getvalue()


def verb(argv: list[str]) -> str:
    rest = [a for a in argv]
    while rest and rest[0].startswith("--"):
        rest = rest[2:] if rest[0] == "--db" else rest[1:]
    return rest[0]


class Onboarding(unittest.TestCase):
    def test_the_page_covers_the_whole_flow_in_order(self) -> None:
        verbs = [verb(shlex.split(c)) for c in doc_commands()]
        order = ["init", "scan", "import", "review", "correct", "erase", "incident", "doctor"]
        positions = [verbs.index(v) for v in order]
        self.assertEqual(positions, sorted(positions), verbs)
        self.assertEqual(set(doc_files()), {"export.jsonl", "mapping.json"})

    def test_every_command_on_the_page_runs_in_order(self) -> None:
        ids: dict[str, str] = {}
        cwd = os.getcwd()
        with TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                for name, body in doc_files().items():
                    Path(name).write_text(body, encoding="utf-8")
                for command in doc_commands():
                    for name, value in ids.items():
                        command = command.replace(f"<{name}>", value)
                    self.assertNotRegex(command, r"<[a-z-]+>", f"unresolved placeholder: {command}")
                    argv = shlex.split(command)
                    code, out = run(argv)
                    self.assertEqual(code, EXPECTED_EXIT.get(verb(argv), 0), f"{command}\n{out}")
                    self._capture(argv, out, ids)
                self._check_outcome(ids)
            finally:
                os.chdir(cwd)

    def _capture(self, argv: list[str], out: str, ids: dict[str, str]) -> None:
        name = verb(argv)
        if name == "scan":
            rules = {f["rule"]: f["kind"] for f in
                     json.loads(Path("scan.json").read_text(encoding="utf-8"))["findings"]}
            self.assertEqual(rules.get("MF-SEC-001"), "VERIFIED_VIOLATION")
            self.assertEqual(rules.get("MF-CONF-001"), "SUSPECTED_ANOMALY")
            self.assertEqual(rules.get("MF-COV-002"), "UNKNOWN")
        elif name == "import":
            code, text = run(["--db", "mf/store.db", "--json", "list"])
            self.assertEqual(code, 0)
            for m in json.loads(text):
                key = ("old-id" if "40 Nm" in m["content"] else
                       "new-id" if "55 Nm" in m["content"] else
                       "escalate-id" if "Escalate" in m["content"] else "secret-id")
                ids[key] = m["id"]
            self.assertEqual(len(ids), 4)
        elif name == "correct" and "--apply" not in argv:
            ids["preview-digest"] = json.loads(out)["digest"]

    def _check_outcome(self, ids: dict[str, str]) -> None:
        code, text = run(["--db", "mf/store.db", "--json", "list"])
        self.assertEqual(code, 0)
        state = {m["id"]: m["lifecycle_state"] for m in json.loads(text)}
        self.assertEqual(state[ids["old-id"]], "quarantined")
        self.assertEqual(state[ids["new-id"]], "active")
        self.assertEqual(state[ids["escalate-id"]], "active")
        report = Path("onboarding-report.md").read_text(encoding="utf-8")
        self.assertIn("superseded by the September manual", report)
        self.assertNotIn("hunter2", report)
        self.assertNotIn("hunter2", Path("mf/store.db").read_bytes().decode("latin-1"))

    def test_a_scan_without_the_mapping_is_not_called_clean(self) -> None:
        with TemporaryDirectory() as tmp:
            export = Path(tmp) / "export.jsonl"
            export.write_text(doc_files()["export.jsonl"], encoding="utf-8")
            code, _ = run(["scan", "--provider", "jsonl", "--source", str(export)])
        self.assertEqual(code, 3)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
