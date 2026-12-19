"""A process killed during a correction leaves all of it or none of it (CP14-06).

The worker is a real child that calls `os._exit`, so the assertions are about
what reached disk, not about what the code closed politely.
"""

from __future__ import annotations

from memorygovfabric import LifecycleState, correction
from memorygovfabric.dispatcher import Dispatcher
from memorygovfabric.transport import InProcessTransport

from tests.test_multiprocess_crash import MultiProcessCase


class CorrectionRestart(MultiProcessCase):
    def test_killed_inside_a_correction_leaves_nothing(self) -> None:
        memory_id = self.seed_origin()
        self.run_worker("share", str(self.origin_path), str(self.alice_path), expect_crash=False)
        ids = self.store_ids()
        self.run_worker("crash_mid_correction", str(self.origin_path), ids["alice"])
        origin = self.open(self.origin_path)
        self.assertIs(origin.get(memory_id).lifecycle_state, LifecycleState.ACTIVE)
        self.assertEqual(origin.outbox.pending(), [])
        self.assertEqual(origin.retractions_since(-1), [])
        self.assertTrue(origin.log.chain.verify(origin.log.read()))

    def test_killed_after_a_correction_commits_still_owes_every_recipient(self) -> None:
        memory_id = self.seed_origin()
        at_alice = self.run_worker("share", str(self.origin_path), str(self.alice_path),
                                   expect_crash=False)
        ids = self.store_ids()
        self.run_worker("crash_after_correction", str(self.origin_path), ids["alice"])
        origin = self.open(self.origin_path)
        self.assertIs(origin.get(memory_id).lifecycle_state, LifecycleState.QUARANTINED)
        self.assertEqual([r.recipient for r in origin.outbox.pending()], [ids["alice"]])
        self.assertEqual([row["state"] for row in correction.status(origin, memory_id)], ["queued"])
        # The restart then converges: the recipient is told, once.
        alice = self.open(self.alice_path)
        transport = InProcessTransport({origin.store_id: origin, alice.store_id: alice})
        report = Dispatcher(origin, transport).drain()
        self.assertEqual(report.enforced, 1, report.errors)
        self.assertIs(alice.get(at_alice).lifecycle_state, LifecycleState.QUARANTINED)
        self.assertEqual(origin.outbox.pending(), [])
