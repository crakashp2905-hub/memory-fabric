"""What a wrong clock can and cannot change (CP14-06).

Event order is the log's sequence number, never its timestamp, so a clock that
jumps backward reorders nothing. Credential expiry is checked against the
verifying store's clock, so a clock set back *extends* a credential's life: that
is a stated limit, asserted here so it cannot change unnoticed.
"""

from __future__ import annotations

import unittest

from memorygovfabric import LifecycleState, MemoryFabric
from memorygovfabric.identity import IdentityError


class ClockSkew(unittest.TestCase):
    def setUp(self) -> None:
        self.t = [1_000_000_000_000]
        self.fabric = MemoryFabric(":memory:", clock=lambda: self.t[0], auto_activate=True)
        self.addCleanup(self.fabric.close)

    def test_a_clock_that_jumps_back_reorders_nothing(self) -> None:
        f = self.fabric
        first = f.remember("a", "valve 7 is open", tenant_id="tx")
        self.t[0] -= 3_600_000  # an hour backward
        second = f.remember("a", "valve 7 is closed", tenant_id="tx")
        f.quarantine(first, reason="contradicted", actor="alice")
        events = list(f.log.read())
        self.assertGreater(events[0].ts, events[-1].ts, "the control: timestamps really go backward")
        self.assertEqual([e.seq for e in events], sorted(e.seq for e in events))
        self.assertTrue(f.log.chain.verify(events).ok)
        live = {k: v.lifecycle_state for k, v in f.state.memories.items()}
        f.rebuild()
        self.assertEqual(live, {k: v.lifecycle_state for k, v in f.state.memories.items()})
        self.assertIs(f.state.memories[first].lifecycle_state, LifecycleState.QUARANTINED)
        self.assertIs(f.state.memories[second].lifecycle_state, LifecycleState.ACTIVE)

    def test_expiry_follows_the_verifying_clock(self) -> None:
        reg = self.fabric.principals
        reg.register("a", b"a" * 32, tenant_id="tx")
        cred = reg.issue("a", now=self.t[0], ttl_seconds=60)
        reg.verify(cred, self.t[0] + 59_000)
        with self.assertRaises(IdentityError):
            reg.verify(cred, self.t[0] + 61_000)

    def test_a_clock_set_back_extends_credential_life_a_stated_limit(self) -> None:
        reg = self.fabric.principals
        reg.register("a", b"a" * 32, tenant_id="tx")
        cred = reg.issue("a", now=self.t[0], ttl_seconds=60)
        with self.assertRaises(IdentityError):
            reg.verify(cred, self.t[0] + 120_000)
        reg.verify(cred, self.t[0] - 3_600_000)  # accepted: there is no not-before check
        # Revocation does not depend on the clock, so it still closes the gap.
        reg.revoke(cred)
        with self.assertRaises(IdentityError):
            reg.verify(cred, self.t[0] - 3_600_000)


if __name__ == "__main__":
    unittest.main()
