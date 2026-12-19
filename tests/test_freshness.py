"""Strict freshness: leases, partitions, delayed revocation, forged and replayed leases."""

from __future__ import annotations

import os
import tempfile
import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import EVIDENCE_NOT_FRESH, ActionGate, ActionPolicy, ToolRule
from memorygovfabric.federation import offer
from memorygovfabric.governance.firewall import (Firewall, rule_capabilities_must_be_granted,
                                               rule_must_be_active, rule_restricted_stays_private)
from memorygovfabric.freshness import (BAD_SIGNATURE, CLOCK_INVALID, CLOCK_SKEW, EXPIRED, FRESH, LOCAL, NO_LEASE,
                                     UNKNOWN_KEY, VERSION_MISMATCH, WITHDRAWN, FreshnessLease,
                                     LeaseBook, freshness_of, issue_lease)
from memorygovfabric.protocol import PropagationState

KEY, OLD_KEY, ROGUE = b"k" * 32, b"o" * 32, b"r" * 32


def permissive() -> Firewall:
    """Sharing without value evidence, as the federation tests do."""
    return Firewall(rules=[rule_must_be_active, rule_restricted_stays_private,
                           rule_capabilities_must_be_granted])


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000

    def __call__(self) -> int:
        self.t += 1
        return self.t


class Federation(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.origin = MemoryFabric(auto_activate=True, clock=self.clock, firewall=permissive())
        self.peer = MemoryFabric(auto_activate=True, clock=self.clock, firewall=permissive())
        self.addCleanup(self.origin.close)
        self.addCleanup(self.peer.close)
        self.src = self.origin.remember("ag_field", "Valve V-7 pressure reads 4 bar.", scope="federated")
        self.origin.validate(self.src, actor="supervisor")
        result = offer(self.origin, self.src, self.peer, "ag_ops", activate=True)
        self.assertTrue(result.accepted, result)
        self.imported = result.imported_memory_id
        self.book = LeaseBook({self.origin.store_id: {"k1": KEY}},
                              clock_ms=self.peer.now)
        self.gate = ActionGate(self.peer, ActionPolicy(
            tools={"open_valve": ToolRule("open_valve", require_fresh=True, min_authority="untrusted"),
                   "lenient": ToolRule("lenient", min_authority="untrusted")},
            grants={"ag_ops": frozenset({"open_valve", "lenient"})}), leases=self.book)

    def authorize(self, tool: str = "open_valve"):
        cert = self.peer.certify("open-7", [self.imported], "ag_ops")
        return self.gate.authorize(tool, "ag_ops", cert)

    def lease(self, ttl: float = 60.0, key: bytes = KEY, key_id: str = "k1") -> FreshnessLease:
        return issue_lease(self.origin, self.src, ttl, key, key_id)

    # --- the basic contract ---------------------------------------------------

    def test_no_lease_means_strict_refuses_and_lenient_allows(self) -> None:
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), NO_LEASE)
        self.assertIn(EVIDENCE_NOT_FRESH, self.authorize().reason_codes)
        self.assertTrue(self.authorize("lenient").allowed)

    def test_a_valid_lease_allows(self) -> None:
        self.assertIsNone(self.book.accept(self.lease()))
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), FRESH)
        self.assertTrue(self.authorize().allowed)

    def test_fast_and_slow_receiver_clocks_reject_the_lease_but_keep_safe_reads(self) -> None:
        original_clock = self.peer._clock
        for skew_ms in (120_000, -120_000):
            with self.subTest(skew_ms=skew_ms):
                self.book = LeaseBook({self.origin.store_id: {"k1": KEY}},
                                      clock_ms=self.peer.now)
                self.gate.leases = self.book
                self.peer._clock = lambda skew_ms=skew_ms: original_clock() + skew_ms
                lease = self.lease()
                self.assertEqual(self.book.accept(lease), CLOCK_SKEW)
                self.assertFalse(self.authorize().allowed)
                self.assertTrue(self.authorize("lenient").allowed)
                self.assertEqual(self.peer.get(self.imported).id, self.imported)
        self.peer._clock = original_clock

    def test_wall_clock_rollback_cannot_extend_lease_past_monotonic_ttl(self) -> None:
        monotonic = [500_000]
        self.book = LeaseBook({self.origin.store_id: {"k1": KEY}},
                              clock_ms=self.peer.now,
                              monotonic_ms=lambda: monotonic[0])
        self.gate.leases = self.book
        self.assertIsNone(self.book.accept(self.lease(ttl=10)))
        self.assertTrue(self.authorize().allowed)
        original_clock = self.peer._clock
        self.peer._clock = lambda: original_clock() - 120_000
        monotonic[0] += 10_001
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), EXPIRED)
        self.assertFalse(self.authorize().allowed)
        self.assertTrue(self.authorize("lenient").allowed)
        self.peer._clock = original_clock

    def test_malformed_wall_clock_readings_are_refused_without_storing_a_lease(self) -> None:
        lease = self.lease()
        for value in (None, "not-a-clock", True, 1.5, -1):
            with self.subTest(value=value):
                book = LeaseBook({self.origin.store_id: {"k1": KEY}},
                                 clock_ms=lambda value=value: value,
                                 monotonic_ms=lambda: 500_000)
                self.assertEqual(book.accept(lease), CLOCK_INVALID)
                self.assertIsNone(book.get(lease.origin_store_id, lease.memory_id))

        def raising_clock() -> int:
            raise RuntimeError("clock unavailable")

        book = LeaseBook({self.origin.store_id: {"k1": KEY}}, clock_ms=raising_clock)
        self.assertEqual(book.accept(lease), CLOCK_INVALID)
        self.assertIsNone(book.get(lease.origin_store_id, lease.memory_id))

    def test_malformed_monotonic_clock_fails_closed_for_acceptance_and_expiry(self) -> None:
        lease = self.lease()
        for value in (None, "not-a-clock", True, 1.5, -1):
            with self.subTest(value=value):
                book = LeaseBook({self.origin.store_id: {"k1": KEY}},
                                 clock_ms=self.peer.now,
                                 monotonic_ms=lambda value=value: value)
                self.assertEqual(book.accept(lease), CLOCK_INVALID)
                self.assertIsNone(book.get(lease.origin_store_id, lease.memory_id))

        book = LeaseBook({self.origin.store_id: {"k1": KEY}}, clock_ms=self.peer.now)
        self.assertIsNone(book.accept(lease))
        book._monotonic_ms = lambda: None
        self.assertTrue(book.expired_monotonically(lease.origin_store_id, lease.memory_id))

        def raising_clock() -> int:
            raise RuntimeError("monotonic clock unavailable")

        broken = LeaseBook({self.origin.store_id: {"k1": KEY}},
                           clock_ms=self.peer.now, monotonic_ms=raising_clock)
        self.assertEqual(broken.accept(lease), CLOCK_INVALID)

    def test_monotonic_clock_rollback_expires_the_held_lease(self) -> None:
        lease = self.lease()
        readings = iter((100_000, 99_999))
        book = LeaseBook({self.origin.store_id: {"k1": KEY}},
                         clock_ms=self.peer.now,
                         monotonic_ms=lambda: next(readings))
        self.assertIsNone(book.accept(lease))
        self.assertTrue(book.expired_monotonically(lease.origin_store_id, lease.memory_id))

    def test_recovered_monotonic_clock_does_not_revive_expired_lease(self) -> None:
        lease = self.lease()
        readings = iter((100_000, None, 100_001, 100_002, 100_003))
        book = LeaseBook({self.origin.store_id: {"k1": KEY}},
                         clock_ms=self.peer.now,
                         monotonic_ms=lambda: next(readings))
        self.assertIsNone(book.accept(lease))
        self.assertTrue(book.expired_monotonically(lease.origin_store_id, lease.memory_id))
        self.assertTrue(book.expired_monotonically(lease.origin_store_id, lease.memory_id))

        renewed = self.lease()
        self.assertIsNone(book.accept(renewed))
        self.assertFalse(book.expired_monotonically(renewed.origin_store_id, renewed.memory_id))

    def test_malformed_store_clock_makes_imported_evidence_not_fresh(self) -> None:
        lease = self.lease()
        self.assertIsNone(self.book.accept(lease))
        original_clock = self.peer._clock
        self.peer._clock = lambda: None
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), CLOCK_INVALID)
        self.assertEqual(self.peer.get(self.imported).id, self.imported)
        self.peer._clock = original_clock

    def test_native_evidence_is_fresh_without_a_lease(self) -> None:
        native = self.peer.remember("ag_ops", "Valve V-9 pressure reads 2 bar.", scope="team")
        self.assertEqual(freshness_of(self.peer, native, self.book), LOCAL)

    # --- partition and delayed revocation -----------------------------------

    def test_partition_bounds_staleness_to_one_lease_lifetime(self) -> None:
        """Origin withdraws while partitioned: the importer acts until the lease expires, then stops."""
        self.book.accept(self.lease(ttl=10))
        self.origin.quarantine(self.src, reason="gauge miscalibrated", basis="contradicted")
        # No retraction reaches the peer (partition). Within the lease: allowed.
        self.assertTrue(self.authorize().allowed)
        self.clock.t += 11_000
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), EXPIRED)
        self.assertIn(EVIDENCE_NOT_FRESH, self.authorize().reason_codes)
        self.assertTrue(self.authorize("lenient").allowed)
        self.assertEqual(self.peer.get(self.imported).id, self.imported)

    def test_pending_correction_exposes_old_lease_only_until_its_exact_deadline(self) -> None:
        """An undelivered supersession leaves a bounded, measured stale-action window."""
        elapsed_ms = [0]
        monotonic_base = 700_000
        lease = self.lease(ttl=10)
        self.book = LeaseBook(
            {self.origin.store_id: {"k1": KEY}},
            clock_ms=self.peer.now,
            monotonic_ms=lambda: monotonic_base + elapsed_ms[0],
        )
        self.gate.leases = self.book
        self.assertIsNone(self.book.accept(lease, received_ms=lease.issued_ms))

        self.origin.revise(self.src, "Valve V-7 pressure reads 5 bar.",
                           agent_id="ag_field", reason="calibration correction")
        owed = self.origin.supersede_copies(self.src, actor="supervisor")
        self.assertEqual(len(owed), 1)
        retraction = owed[0]
        self.assertEqual(retraction.origin_memory_version, 1)
        self.assertEqual(self.origin.outbox.state_of(
            retraction.retraction_id, self.peer.store_id), PropagationState.QUEUED)

        # The peer has not received the correction. The old claim can still
        # authorize until the signed TTL boundary, but not at or after it.
        original_peer_clock = self.peer._clock
        self.peer._clock = lambda: lease.issued_ms + elapsed_ms[0]
        immediate = self.authorize()
        self.assertTrue(immediate.allowed, immediate.reason_codes)
        observed_start_ms = elapsed_ms[0]
        self.assertGreaterEqual(observed_start_ms, 0)
        self.assertLess(observed_start_ms, 10_000)

        elapsed_ms[0] = 9_999
        last_valid = self.authorize()
        self.assertTrue(last_valid.allowed, last_valid.reason_codes)

        elapsed_ms[0] = 10_000
        at_expiry = self.authorize()
        self.assertFalse(at_expiry.allowed)
        self.assertIn(EVIDENCE_NOT_FRESH, at_expiry.reason_codes)
        self.assertTrue(self.peer.get(self.imported).content.endswith("4 bar."))
        self.assertEqual(self.origin.outbox.state_of(
            retraction.retraction_id, self.peer.store_id), PropagationState.QUEUED)
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), EXPIRED)
        self.peer._clock = original_peer_clock
        # Report exact boundary observations for the machine-readable result.
        self.partition_timing = {
            "lease_ttl_ms": lease.expires_ms - lease.issued_ms,
            "observed_start_ms": observed_start_ms,
            "last_allowed_elapsed_ms": 9_999,
            "first_denied_elapsed_ms": 10_000,
            "retraction_state": self.origin.outbox.state_of(
                retraction.retraction_id, self.peer.store_id).value,
        }

    def test_a_renewal_after_withdrawal_carries_the_withdrawal(self) -> None:
        """The retraction is delayed, but the next lease renewal already says withdrawn."""
        self.book.accept(self.lease())
        self.origin.quarantine(self.src, reason="wrong", basis="contradicted")
        self.book.accept(self.lease())
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), WITHDRAWN)
        self.assertFalse(self.authorize().allowed)

    def test_a_replayed_old_lease_cannot_undo_a_withdrawal(self) -> None:
        old = self.lease()
        self.origin.quarantine(self.src, reason="wrong", basis="contradicted")
        self.book.accept(self.lease())
        self.book.accept(old)  # replay of the earlier "active" lease
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), WITHDRAWN)

    # --- forged, rogue and mismatched leases --------------------------------

    def test_a_forged_lease_is_rejected(self) -> None:
        forged = self.lease(key=ROGUE)
        self.assertEqual(self.book.accept(forged), BAD_SIGNATURE)
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), NO_LEASE)
        self.assertFalse(self.authorize().allowed)
        self.assertTrue(self.authorize("lenient").allowed)
        self.assertEqual(self.peer.get(self.imported).id, self.imported)

    def test_a_compromised_peer_cannot_vouch_for_another_store(self) -> None:
        rogue = MemoryFabric(auto_activate=True, clock=self.clock)
        self.addCleanup(rogue.close)
        self.book.peer_keys[rogue.store_id] = {"k1": ROGUE}
        fake = FreshnessLease(rogue.store_id, self.src, 1, self.clock(), self.clock.t + 60_000)
        self.assertIsNone(self.book.accept(fake.signed(ROGUE)))
        # It verifies under the rogue's own key, but it is about the rogue's
        # store, not the origin's, so it says nothing about this import.
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), NO_LEASE)

    def test_a_lease_for_another_version_does_not_count(self) -> None:
        self.origin.revise(self.src, "Valve V-7 pressure reads 5 bar.", "ag_field", reason="recal")
        self.book.accept(self.lease())
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), VERSION_MISMATCH)

    def test_key_rotation_with_an_overlap_window(self) -> None:
        self.book.peer_keys[self.origin.store_id] = {"k2": KEY, "k1": OLD_KEY}
        self.assertIsNone(self.book.accept(self.lease(key=OLD_KEY, key_id="k1")))
        self.assertTrue(self.authorize().allowed)
        del self.book.peer_keys[self.origin.store_id]["k1"]  # overlap ends
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), UNKNOWN_KEY)
        self.assertIsNone(self.book.accept(self.lease(key=KEY, key_id="k2")))
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), FRESH)

    def test_tampering_with_a_held_lease_is_detected(self) -> None:
        good = self.lease()
        self.book.accept(good)
        from dataclasses import replace
        self.book._leases[(good.origin_store_id, good.memory_id)] = replace(
            good, expires_ms=good.expires_ms + 10**9)
        self.assertEqual(freshness_of(self.peer, self.imported, self.book), BAD_SIGNATURE)

    def test_saved_leases_are_re_verified_on_load(self) -> None:
        self.book.accept(self.lease())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "leases.json")
        self.book.save(path)
        fresh = LeaseBook({self.origin.store_id: {"k1": KEY}},
                          clock_ms=self.peer.now)
        self.assertEqual(fresh.load(path), 1)
        wrong_keys = LeaseBook({self.origin.store_id: {"k1": ROGUE}},
                               clock_ms=self.peer.now)
        self.assertEqual(wrong_keys.load(path), 0)

    def test_restart_without_leases_fails_safe(self) -> None:
        self.book.accept(self.lease())
        self.gate.leases = None  # a restart that did not load the book
        self.assertIn(EVIDENCE_NOT_FRESH, self.authorize().reason_codes)


if __name__ == "__main__":
    unittest.main()
