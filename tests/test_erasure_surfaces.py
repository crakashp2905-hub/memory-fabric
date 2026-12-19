"""Erasure across derived memories and exports (CP02-07).

Content, indexes, caches, branches, retractions and backups are pinned in
`test_erasure.py`, `test_erasure_residue.py`, `test_cipher.py`,
`test_backup_custody.py` and `test_restore_erasure_reconciliation.py`. This
file covers what a subject-access answer also has to account for: summaries
and conclusions written from the erased memory, and what the store exports
after the erasure.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from memorygovfabric import MemoryFabric
from memorygovfabric.cli import main
from memorygovfabric.decay import SUMMARY_KEY
from memorygovfabric.governance.erasure import ERASED_MARKER
from memorygovfabric.portable import export_events

PRIVATE_TEXT = "Customer Mira Okafor lives at 14 Larch Lane and pays by card ending 4417."


class DerivedMemories(unittest.TestCase):
    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.m = self.f.remember("crm", PRIVATE_TEXT, scope="team")

    def test_a_summary_written_from_it_is_erased_with_it(self) -> None:
        summary = self.f.derive("summariser", "Okafor: Larch Lane, card 4417.", parents=[self.m],
                                context={SUMMARY_KEY: {"lo": 0, "hi": 1}}, scope="team")
        self.f.erase_content(self.m, reason="subject request", actor="dpo")
        self.assertEqual(self.f.get(summary).content, ERASED_MARKER)
        self.assertNotIn(summary, self.f.erasure_scope(self.m)["derived_not_erased"])

    def test_a_derived_conclusion_is_named_for_review_not_silently_kept(self) -> None:
        child = self.f.derive("analyst", "A Larch Lane customer pays by card.", parents=[self.m],
                              scope="team")
        self.f.erase_content(self.m, reason="subject request", actor="dpo")
        scope = self.f.erasure_scope(self.m)
        self.assertEqual(scope["derived_not_erased"], [child])
        self.assertIn("review", scope["derived_not_erased_note"])
        self.f.erase_content(child, reason="restates an erased record", actor="dpo")
        self.assertEqual(self.f.erasure_scope(self.m)["derived_not_erased"], [])

    def test_only_permitted_audit_metadata_remains(self) -> None:
        self.f.erase_content(self.m, reason="subject request", actor="dpo")
        scope = self.f.erasure_scope(self.m)
        self.assertTrue(all(scope["reached"].values()), scope["reached"])
        self.assertEqual((scope["reason"], scope["erased"]), ("subject request", True))
        events = [e for e in self.f.log.read() if e.type == "ContentErased"]
        self.assertEqual(len(events), 1)
        self.assertNotIn("Larch", json.dumps(events[0].payload))


class Exports(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "store.db"
        f = MemoryFabric(str(self.db), auto_activate=True)
        self.m = f.remember("crm", PRIVATE_TEXT, scope="team")
        self.kept = f.remember("crm", "Depot opens at 07:00 on weekdays.", scope="team")
        f.erase_content(self.m, reason="subject request", actor="dpo")
        f.close()

    def cli(self, *argv: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            main(["--db", str(self.db), *argv])
        return out.getvalue()

    def test_an_event_export_after_erasure_holds_no_plaintext(self) -> None:
        f = MemoryFabric(str(self.db))
        self.addCleanup(f.close)
        target = self.dir / "events.jsonl"
        export_events(f, target)
        text = target.read_text(encoding="utf-8")
        # Phrases, not the bare digits: a four-digit run occurs by chance in
        # event ids and millisecond timestamps (it failed CI on macOS once).
        for fragment in ("Okafor", "Larch", "card ending 4417", "card 4417"):
            self.assertNotIn(fragment, text)
        self.assertIn(self.m, text)

    def test_command_line_views_show_the_marker(self) -> None:
        for argv in (("show", self.m), ("--json", "show", self.m), ("lineage", self.m),
                     ("search", "customer address payment")):
            with self.subTest(argv=argv):
                out = self.cli(*argv)
                for fragment in ("Okafor", "Larch", "card ending 4417", "card 4417"):
                    self.assertNotIn(fragment, out)

    def test_a_ledger_export_holds_ids_only(self) -> None:
        ledger = self.dir / "ledger.json"
        self.cli("export-erasure-ledger", str(ledger))
        text = ledger.read_text(encoding="utf-8")
        self.assertIn(self.m, text)
        self.assertNotIn("Larch", text)
        self.assertNotIn("subject request", text)


if __name__ == "__main__":
    unittest.main()
