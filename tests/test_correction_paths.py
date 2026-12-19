"""Correction propagation: concurrent corrections and restored backups (CP02-06).

Cycles, duplicate and delayed delivery, offline peers and restarts are pinned
in `test_retraction_protocol.py`, `test_transitive_retraction.py` and
`test_federation_transport.py`; independent support surviving a correction in
`test_correction.py::IndependentSupportSurvives`. This file covers the two
paths those do not: two operators correcting at once, and a backup taken
before a correction being restored after it.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from memorygovfabric import MemoryFabric
from memorygovfabric.cli import main
from memorygovfabric.correction import StalePreview, apply, preview
from memorygovfabric.model import LifecycleState


class ConcurrentCorrections(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "store.db")
        self.f = MemoryFabric(self.path, auto_activate=True)
        self.addCleanup(self.f.close)
        self.root = self.f.remember("a", "Pump P1 runs at 4 bar.", scope="team")
        self.child = self.f.derive("a", "Line 1 is safe at 4 bar.", parents=[self.root],
                                   scope="team")

    def test_the_second_of_two_previewed_corrections_is_refused_as_stale(self) -> None:
        first, second = preview(self.f, self.root), preview(self.f, self.root)
        apply(self.f, self.root, reason="wrong", actor="lead", preview_digest=first.digest)
        with self.assertRaises(StalePreview):
            apply(self.f, self.root, reason="also wrong", actor="other-lead",
                  preview_digest=second.digest)
        retractions = [e for e in self.f.log.read() if e.type == "RetractionRequested"]
        self.assertEqual(len(retractions), 1)

    def test_two_concurrent_revisions_of_one_version_conflict(self) -> None:
        from memorygovfabric import RevisionConflictError

        version = self.f.get(self.root).version
        self.f.revise(self.root, "Pump P1 runs at 3.5 bar.", agent_id="a", reason="bulletin",
                      expected_version=version)
        with self.assertRaises(RevisionConflictError):
            self.f.revise(self.root, "Pump P1 runs at 3.8 bar.", agent_id="b", reason="memo",
                          expected_version=version)
        self.assertEqual(self.f.get(self.root).content, "Pump P1 runs at 3.5 bar.")

    def test_corrections_from_two_processes_serialise(self) -> None:
        other = MemoryFabric(self.path, auto_activate=True)
        self.addCleanup(other.close)
        sibling = self.f.remember("b", "Pump P2 runs at 6 bar.", scope="team")
        errors: list[BaseException] = []

        def correct(store: MemoryFabric, memory_id: str, actor: str) -> None:
            try:
                apply(store, memory_id, reason="wrong", actor=actor)
            except BaseException as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=correct, args=(self.f, self.root, "lead")),
                   threading.Thread(target=correct, args=(other, sibling, "other-lead"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(errors, [])
        reopened = MemoryFabric(self.path)
        self.addCleanup(reopened.close)
        states = {m: reopened.get(m).lifecycle_state for m in (self.root, sibling, self.child)}
        self.assertEqual(states[self.root], LifecycleState.QUARANTINED)
        self.assertEqual(states[sibling], LifecycleState.QUARANTINED)
        self.assertEqual(states[self.child], LifecycleState.CONTESTED)
        self.assertTrue(reopened.log.chain.verify(reopened.log.read()).ok)


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(list(argv))
    return code, out.getvalue()


class RestoringABackupFromBeforeACorrection(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.db"
        f = MemoryFabric(str(self.source), auto_activate=True)
        self.wrong = f.remember("a", "Pump P1 runs at 4 bar.", scope="team")
        self.child = f.derive("a", "Line 1 is safe at 4 bar.", parents=[self.wrong], scope="team")
        self.kept = f.remember("b", "Pump P2 runs at 6 bar.", scope="team")
        f.close()
        self.backup = self.root / "old.db"
        self.assertEqual(run("--db", str(self.source), "backup", str(self.backup))[0], 0)
        f = MemoryFabric(str(self.source))
        apply(f, self.wrong, reason="bulletin: 3.5 bar", actor="lead")
        f.close()
        self.ledger = self.root / "ledger.json"
        self.assertEqual(run("--db", str(self.source), "export-erasure-ledger",
                             str(self.ledger))[0], 0)

    def restore(self, ledger: Path) -> tuple[MemoryFabric, str]:
        dest = self.root / "restored"
        code, out = run("restore", str(self.backup), str(dest), "--erasure-ledger", str(ledger))
        self.assertEqual(code, 0, out)
        restored = MemoryFabric(str(dest / "store.db"))
        self.addCleanup(restored.close)
        return restored, out

    def test_the_ledger_lists_the_withdrawal_without_content(self) -> None:
        text = self.ledger.read_text(encoding="utf-8")
        ledger = json.loads(text)
        self.assertEqual(ledger["format"], "memory-fabric-erasure-ledger/2")
        self.assertEqual([w["memory_id"] for w in ledger["withdrawals"]], [self.wrong])
        self.assertNotIn("Pump", text)

    def test_the_corrected_memory_does_not_come_back(self) -> None:
        restored, out = self.restore(self.ledger)
        self.assertIn("re-withdrew 1 corrected record(s)", out)
        self.assertEqual(restored.get(self.wrong).lifecycle_state, LifecycleState.QUARANTINED)
        self.assertEqual(restored.get(self.child).lifecycle_state, LifecycleState.CONTESTED)
        self.assertEqual(restored.get(self.kept).lifecycle_state, LifecycleState.ACTIVE)
        exposed = [m.id for m in restored.retrieve("x", "pump P1 bar", k=5).exposed]
        self.assertNotIn(self.wrong, exposed)
        self.assertTrue(restored.log.chain.verify(restored.log.read()).ok)

    def test_a_format_1_ledger_says_corrections_are_not_reconciled(self) -> None:
        old = json.loads(self.ledger.read_text(encoding="utf-8"))
        v1 = self.root / "v1.json"
        v1.write_text(json.dumps({"format": "memory-fabric-erasure-ledger/1",
                                  "store_id": old["store_id"], "erasures": old["erasures"]}),
                      encoding="utf-8")
        restored, out = self.restore(v1)
        self.assertIn("lists no corrections", out)
        self.assertEqual(restored.get(self.wrong).lifecycle_state, LifecycleState.ACTIVE)

    def test_malformed_withdrawals_are_refused(self) -> None:
        bad = json.loads(self.ledger.read_text(encoding="utf-8"))
        bad["withdrawals"] = [{"memory_id": ""}]
        path = self.root / "bad.json"
        path.write_text(json.dumps(bad), encoding="utf-8")
        code, _ = run("restore", str(self.backup), str(self.root / "r2"),
                      "--erasure-ledger", str(path))
        self.assertEqual(code, 2)
        self.assertFalse((self.root / "r2").exists())


if __name__ == "__main__":
    unittest.main()
