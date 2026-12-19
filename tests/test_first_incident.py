"""docs/FIRST_INCIDENT.md runs, command by command, exactly as written."""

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

DOC = Path(__file__).resolve().parents[1] / "docs" / "FIRST_INCIDENT.md"


def doc_commands() -> list[str]:
    """Every `$ memorygovfabric ...` line inside a console block, in order."""
    commands: list[str] = []
    inside = False
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            inside = line.strip() == "```console"
            continue
        if inside and line.startswith("$ memorygovfabric "):
            commands.append(line[len("$ memorygovfabric ") :])
    return commands


def run(argv: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(argv)
    return code, out.getvalue()


class FirstIncident(unittest.TestCase):
    def test_the_page_lists_the_whole_lifecycle(self) -> None:
        joined = " ".join(doc_commands())
        for step in ("demo", "search", "blast-radius", "incidents open", "contain", "replace",
                     "validate", "recover", "verify", "close", "export"):
            self.assertIn(step, joined)

    def test_every_command_on_the_page_runs_in_order(self) -> None:
        commands = doc_commands()
        self.assertGreaterEqual(len(commands), 12)
        ids: dict[str, str] = {}
        cwd = os.getcwd()
        with TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                for command in commands:
                    for name, value in ids.items():
                        command = command.replace(f"<{name}>", value)
                    self.assertNotRegex(command, r"<[a-z-]+>", f"unresolved placeholder in: {command}")
                    argv = shlex.split(command)
                    code, out = run(argv)
                    self.assertEqual(code, 0, f"{command}\n{out}")
                    self._capture(argv, out, ids)
                self._check_outcome(ids)
            finally:
                os.chdir(cwd)

    def _capture(self, argv: list[str], out: str, ids: dict[str, str]) -> None:
        if argv[2:4] == ["search", "staging cluster"] and "memory-id" not in ids:
            # The page tells the reader to take this id from the search output.
            code, text = run([*argv[:2], "--json", *argv[2:]])
            self.assertEqual(code, 0)
            hits = json.loads(text)["memories"]
            ids["memory-id"] = next(h["id"] for h in hits if "eu-west-2" in h["content"])
        elif "incidents" in argv and "open" in argv:
            ids["incident-id"] = json.loads(out)["incident_id"]
        elif "incidents" in argv and "replace" in argv:
            ids["replacement-id"] = json.loads(out)["candidate"]
        elif "incidents" in argv and "verify" in argv:
            self.assertTrue(json.loads(out)["verified"], out)

    def _check_outcome(self, ids: dict[str, str]) -> None:
        code, text = run(["--db", "first.db", "--json", "search", "staging cluster"])
        self.assertEqual(code, 0)
        live = {h["id"] for h in json.loads(text)["memories"] if h["retrievable"]}
        self.assertNotIn(ids["memory-id"], live)
        code, text = run(["--db", "first.db", "--json", "list"])
        state = {m["id"]: m["lifecycle_state"] for m in json.loads(text)}
        self.assertEqual(state[ids["replacement-id"]], "active")
        self.assertNotEqual(state[ids["memory-id"]], "active")
        code, text = run(["--db", "first.db", "incidents", "export", ids["incident-id"]])
        self.assertEqual(code, 0)
        record = json.loads(text)
        self.assertEqual(record["schema"], "memory-fabric-incident/1")
        self.assertEqual(record["incident"]["state"], "CLOSED")
        actors = {h["actor"] for h in record["incident"]["history"]}
        self.assertEqual(actors, {"alice", "bob"})

    def test_the_page_names_what_blast_radius_cannot_see(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        self.assertIn("unknown", text)
        self.assertRegex(text, re.compile(r"lower bound", re.I))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


def _events(db: str) -> int:
    from memorygovfabric import MemoryFabric

    f = MemoryFabric(db)
    try:
        return len(list(f.log.read()))
    finally:
        f.close()


class ChangesNeedANamedActor(unittest.TestCase):
    """CP13-06: a CLI change that withdraws, destroys or widens a memory is attributed."""

    def test_forget_quarantine_erase_and_share_refuse_the_placeholder_actor(self) -> None:
        from memorygovfabric import MemoryFabric

        with TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "s.db")
            f = MemoryFabric(db, auto_activate=True)
            mid = f.remember("ag", "Pump P-7 bolts are torqued to 40 Nm.", scope="team")
            f.close()
            before = _events(db)
            for argv in (["forget", mid, "--reason", "r"],
                         ["quarantine", mid, "--reason", "r"],
                         ["erase", mid, "--reason", "r"],
                         ["share", mid, "--scope", "team"],
                         ["erase", mid, "--reason", "r", "--actor", "operator"]):
                code, _ = run(["--db", db, *argv])
                self.assertEqual(code, 2, argv)
            self.assertEqual(_events(db), before,
                             "a refused change must write nothing")
            code, _ = run(["--db", db, "forget", mid, "--reason", "r", "--actor", "alice"])
            self.assertEqual(code, 0)

    def test_scan_and_previews_write_nothing(self) -> None:
        from memorygovfabric import MemoryFabric

        with TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "s.db")
            f = MemoryFabric(db, auto_activate=True)
            mid = f.remember("ag", "Pump P-7 bolts are torqued to 40 Nm.", scope="team")
            f.close()
            before = _events(db)
            for argv in (["correct", mid], ["blast-radius", mid], ["incident", mid], ["list"],
                         ["attention"], ["search", "pump"]):
                code, _ = run(["--db", db, *argv])
                self.assertEqual(code, 0, argv)
            self.assertEqual(_events(db), before)
