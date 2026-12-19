"""A full disk is a refused write, not a corrupted or divergent store.

SQLite's page limit stands in for a full volume: writes past it raise
`database or disk is full`. What must hold: the failed write raises, nothing
half-written remains, the live state equals what a fresh open replays from the
log, the hash chain still verifies, and writes resume once space returns.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import tempfile
import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.sdk import agent


class DiskFull(unittest.TestCase):
    def test_a_full_store_refuses_cleanly_and_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "store.db")
            fabric = MemoryFabric(db)
            writer = agent(fabric, "ag_a")
            writer.remember("the first memory survives")
            conn = fabric.log._conn
            pages = conn.execute("PRAGMA page_count").fetchone()[0]
            conn.execute(f"PRAGMA max_page_count={pages}")

            refused = False
            written = 0
            for i in range(500):
                try:
                    writer.remember(f"filler memory {i} " + "x" * 400)
                    written += 1
                except sqlite3.OperationalError as exc:
                    self.assertIn("full", str(exc))
                    refused = True
                    break
            self.assertTrue(refused, "the page limit never refused a write")

            live = set(fabric.state.memories)
            self.assertEqual(len(live), 1 + written, "state holds a write the log refused")

            conn.execute("PRAGMA max_page_count=1000000")
            writer.remember("a write after space returns")
            live = set(fabric.state.memories)
            fabric.close()

            with contextlib.closing(MemoryFabric(db)) as reopened:
                self.assertEqual(live, set(reopened.state.memories),
                                 "the live projection diverged from the log")
                self.assertEqual(len(live), 2 + written)
                contents = {m.content for m in reopened.state.memories.values()}
                self.assertIn("the first memory survives", contents)
                self.assertTrue(reopened.log.chain.verify(reopened.log.read()).ok)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
