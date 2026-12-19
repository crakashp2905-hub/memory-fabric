"""Overload: noisy tenants, atomic worker reservation, bounded work, cancellation (CP14-03).

* One agent's burst cannot spend another agent's budget.
* The worker budget never grants more than its capacity under concurrent acquisition.
* A server with no free worker answers 503 at once, writes nothing, and recovers.
* A client that disconnects mid-body gives its worker back.
"""

from __future__ import annotations

import socket
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from memorygovfabric.agent_api import (AgentApi, RateLimit, RateLimiter, WorkerBudget,
                                     build_agent_server)

from tests.test_agent_api import ApiCase


class NoisyTenant(unittest.TestCase):
    def test_one_agents_burst_does_not_spend_anothers_budget(self) -> None:
        now = [100.0]
        limiter = RateLimiter(rate=1.0, burst=3, clock=lambda: now[0])
        allowed = sum(1 for _ in range(1000) if limiter.acquire("tn_noisy:ag_noisy") == 0.0)
        self.assertEqual(allowed, 3, "the noisy agent gets exactly its burst")
        for quiet in range(20):
            self.assertEqual(limiter.acquire(f"tn_quiet:ag_{quiet}"), 0.0)

    def test_control_a_shared_bucket_would_starve_the_quiet_agent(self) -> None:
        now = [100.0]
        limiter = RateLimiter(rate=1.0, burst=3, clock=lambda: now[0])
        for _ in range(1000):
            limiter.acquire("shared")
        self.assertGreater(limiter.acquire("shared"), 0.0)  # the failure the keys prevent


class AtomicReservation(unittest.TestCase):
    def test_concurrent_acquisition_never_exceeds_capacity(self) -> None:
        for capacity in (1, 5, 17):
            budget = WorkerBudget(capacity)
            barrier = threading.Barrier(64)

            def grab(_: int) -> bool:
                barrier.wait()
                return budget.try_acquire()

            with ThreadPoolExecutor(max_workers=64) as pool:
                granted = sum(pool.map(grab, range(64)))
            self.assertEqual(granted, capacity)
            for _ in range(granted):
                budget.release()
            self.assertEqual(sum(budget.try_acquire() for _ in range(capacity + 3)), capacity,
                             "every release returned exactly one slot")

    def test_a_non_atomic_budget_would_over_grant(self) -> None:
        """The control: a check-then-set counter does exceed capacity under the same load."""
        class Racy:
            def __init__(self, capacity: int) -> None:
                self.free = capacity

            def try_acquire(self) -> bool:
                if self.free > 0:
                    time.sleep(0.001)  # the window a real race has
                    self.free -= 1
                    return True
                return False

        budget = Racy(5)
        barrier = threading.Barrier(32)

        def grab(_: int) -> bool:
            barrier.wait()
            return budget.try_acquire()

        with ThreadPoolExecutor(max_workers=32) as pool:
            granted = sum(pool.map(grab, range(32)))
        self.assertGreater(granted, 5)


class ServerOverload(ApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = AgentApi(self.service, limits=RateLimit(max_workers=1))
        self.addCleanup(self._close_small)
        self.small = build_agent_server(self.api, port=0)
        self.small_port = self.small.server_address[1]
        threading.Thread(target=self.small.serve_forever, daemon=True).start()

    def _close_small(self) -> None:
        self.small.shutdown()
        self.small.server_close()

    def _post(self, body: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.small_port), timeout=10) as s:
            s.sendall(b"POST /v1/remember HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                      b"Authorization: Bearer " + self.token().encode() + b"\r\n"
                      b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n"
                      + body)
            return s.recv(4096)

    def test_no_free_worker_is_a_fast_503_that_writes_nothing_and_recovers(self) -> None:
        self.assertTrue(self.api.worker_budget.try_acquire())  # the only worker is busy
        head = self.fabric.log.head_seq
        started = time.monotonic()
        reply = self._post(b'{"content": "overload write"}')
        self.assertIn(b" 503 ", reply.split(b"\r\n")[0])
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(self.fabric.log.head_seq, head)
        self.api.worker_budget.release()
        self.assertIn(b" 200 ", self._post(b'{"content": "after recovery"}').split(b"\r\n")[0])

    def _wait(self, want_free: bool) -> bool:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            free = self.api.worker_budget.try_acquire()
            if free:
                self.api.worker_budget.release()
            if free == want_free:
                return True
            time.sleep(0.02)
        return False

    def test_a_client_that_disconnects_mid_body_gives_its_worker_back(self) -> None:
        head = self.fabric.log.head_seq
        s = socket.create_connection(("127.0.0.1", self.small_port), timeout=10)
        s.sendall(b"POST /v1/remember HTTP/1.1\r\nHost: x\r\nContent-Length: 500\r\n"
                  b"Authorization: Bearer " + self.token().encode() + b"\r\n\r\n{\"con")
        self.assertTrue(self._wait(want_free=False), "the stalled request should hold the worker")
        s.close()  # the client cancels
        self.assertTrue(self._wait(want_free=True), "the worker was never returned")
        self.assertEqual(self.fabric.log.head_seq, head, "a cancelled request wrote nothing")


if __name__ == "__main__":
    unittest.main()
