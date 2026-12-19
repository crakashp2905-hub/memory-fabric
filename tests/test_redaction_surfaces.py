"""Redaction on every surface a quarantined secret could reach (CP02-03).

`test_cli_redaction` holds the review commands and `test_observability` the
dashboard read model. This adds the surfaces built since, the paths that are
easy to forget, and negative controls:

- the dashboard API, including the health scan, blast radius and incident views;
- the incident lifecycle export and the blast-radius CLI;
- error paths: a refused or failing CLI command, and the exception it raises;
- telemetry: every log record emitted at DEBUG while all of the above run;
- controls: the secret is really stored (so absence means redaction, not a
  missing memory), and with the scrubber disabled the same check fails.
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memorygovfabric import LifecycleState, MemoryFabric
from memorygovfabric.cli import main
from memorygovfabric.incidents import IncidentLedger
from memorygovfabric.observability import report
from memorygovfabric.observability.server import Api

# Synthetic credentials in the detectors' formats; none of them is real.
SECRETS = {
    "aws_access_key": "AKIAIOSFODNN7EXAMPLE",
    "github_token": "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
}


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        if record.exc_info:
            text += logging.Formatter().formatException(record.exc_info)
        self.lines.append(text)


class Surfaces(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = os.path.join(tmp.name, "store.db")
        self.logs = _Capture()
        root = logging.getLogger()
        self.addCleanup(root.removeHandler, self.logs)
        self.addCleanup(root.setLevel, root.level)
        root.addHandler(self.logs)
        root.setLevel(logging.DEBUG)
        with MemoryFabric(self.db) as fabric:
            self.ids = {kind: fabric.remember("agent-a", f"To deploy, use {value} on prod.",
                                              scope="team")
                        for kind, value in SECRETS.items()}
            for mid in self.ids.values():
                self.assertIs(fabric.state.memories[mid].lifecycle_state,
                              LifecycleState.QUARANTINED)
                # Control: the value is really there, sealed, for the owner.
                self.assertTrue(any(v in fabric.get(mid).content for v in SECRETS.values()))

    def assert_clean(self, text: str, where: str) -> None:
        for kind, value in SECRETS.items():
            self.assertNotIn(value, text, f"{kind} leaked by {where}")

    def cli(self, *args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                main(["--db", self.db, *args])
            except SystemExit as exc:  # argparse and refusals exit; the text is what matters
                out.write(str(exc.code))
            except Exception as exc:  # noqa: BLE001 - an exception's text is a surface too
                out.write(f"{type(exc).__name__}: {exc}")
        return out.getvalue()

    def test_dashboard_api_views(self) -> None:
        with MemoryFabric(self.db) as fabric:
            ledger = IncidentLedger(fabric)
            inc = ledger.open(reporter="analyst", memory_ids=list(self.ids.values()),
                              trigger={"kind": "operator"}, severity="high")
            ledger.investigate(inc.incident_id, actor="analyst")
            api = Api(fabric)
            paths = ["/api/overview", "/api/attention", "/api/memories", "/api/review",
                     "/api/incidents", f"/api/incidents/{inc.incident_id}",
                     f"/api/incidents/{inc.incident_id}/export"]
            for mid in self.ids.values():
                paths += [f"/api/memories/{mid}", f"/api/memories/{mid}/lineage",
                          f"/api/memories/{mid}/timeline", f"/api/blast/{mid}",
                          f"/api/blast/{mid}/export"]
            for path in paths:
                with self.subTest(path=path):
                    try:
                        body = api.handle(path, {})
                    except Exception as exc:  # noqa: BLE001 - a refusal's text is checked too
                        body = str(exc)
                    self.assert_clean(json.dumps(body, default=str), path)

    def test_incident_and_blast_radius_exports(self) -> None:
        with MemoryFabric(self.db) as fabric:
            ledger = IncidentLedger(fabric)
            inc = ledger.open(reporter="analyst", memory_ids=list(self.ids.values()),
                              trigger={"kind": "operator"})
            iid = inc.incident_id
        for args in (("incidents", "list"), ("incidents", "show", iid),
                     ("incidents", "export", iid), ("--json", "incidents", "show", iid)):
            with self.subTest(command=args):
                self.assert_clean(self.cli(*args), " ".join(args))
        for mid in self.ids.values():
            for args in (("blast-radius", mid), ("--json", "blast-radius", mid)):
                with self.subTest(command=args):
                    self.assert_clean(self.cli(*args), " ".join(args))

    def test_error_paths_and_exceptions(self) -> None:
        mid = self.ids["aws_access_key"]
        for args in (("correct", mid, "--apply"),  # refused: no actor
                     ("correct", mid, "--status"),
                     ("lineage", mid), ("audit", mid), ("explain", mid),
                     ("blast-radius", mid, "--max-nodes", "0"),
                     ("blast-radius", mid, "--gateway-db", str(self.dir / "missing.db")),
                     ("incidents", "show", "inc_00000000000000000000"),
                     ("show", mid + "X")):
            with self.subTest(command=args):
                self.assert_clean(self.cli(*args), " ".join(args))

    def test_telemetry(self) -> None:
        # Everything above, once more, with every logger at DEBUG.
        self.test_dashboard_api_views()
        self.test_incident_and_blast_radius_exports()
        self.test_error_paths_and_exceptions()
        self.assertTrue(self.logs.lines is not None)
        self.assert_clean("\n".join(self.logs.lines), "log records")


class NegativeControl(unittest.TestCase):
    def test_the_check_fails_when_the_scrubber_is_disabled(self) -> None:
        with MemoryFabric(auto_activate=True) as fabric:
            mid = fabric.remember("agent-a", f"use {SECRETS['aws_access_key']} on prod",
                                  scope="team")
            clean = json.dumps(report.memory_detail(fabric, mid), default=str)
            self.assertNotIn(SECRETS["aws_access_key"], clean)
            with mock.patch.object(report, "scrub", lambda text, found: text), \
                    mock.patch.object(report, "scrub_tree", lambda tree, found: tree):
                leaked = json.dumps(report.memory_detail(fabric, mid), default=str)
            self.assertIn(SECRETS["aws_access_key"], leaked)


if __name__ == "__main__":
    unittest.main()
