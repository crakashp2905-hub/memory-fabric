"""NMO Phase I P0 (NMO-027): concurrent agent/session isolation."""

from __future__ import annotations

import threading
import unittest

from memory_fabric_neural.runtime.sessions import (
    ForeignSessionAccessError,
    SessionManager,
)


class SessionLifecycle(unittest.TestCase):
    def test_opening_a_session_returns_a_unique_id_owned_by_its_agent(self) -> None:
        mgr = SessionManager()
        s1 = mgr.open("agent-a")
        s2 = mgr.open("agent-a")
        self.assertNotEqual(s1.session_id, s2.session_id)
        self.assertEqual(mgr.active_count(), 2)

    def test_closing_removes_the_session(self) -> None:
        mgr = SessionManager()
        s = mgr.open("agent-a")
        mgr.close(s.session_id, agent_id="agent-a")
        self.assertEqual(mgr.active_count(), 0)

    def test_closing_an_already_closed_session_is_idempotent(self) -> None:
        mgr = SessionManager()
        s = mgr.open("agent-a")
        mgr.close(s.session_id, agent_id="agent-a")
        mgr.close(s.session_id, agent_id="agent-a")  # no error


class CrossAgentIsolation(unittest.TestCase):
    def test_a_different_agent_cannot_read_anothers_session(self) -> None:
        mgr = SessionManager()
        s = mgr.open("agent-a")
        with self.assertRaises(ForeignSessionAccessError):
            mgr.get(s.session_id, agent_id="agent-b")

    def test_a_different_agent_cannot_close_anothers_session(self) -> None:
        mgr = SessionManager()
        s = mgr.open("agent-a")
        with self.assertRaises(ForeignSessionAccessError):
            mgr.close(s.session_id, agent_id="agent-b")
        self.assertEqual(mgr.active_count(), 1)  # not closed by the foreign attempt

    def test_each_sessions_cache_is_a_distinct_object(self) -> None:
        mgr = SessionManager()
        s1 = mgr.open("agent-a")
        s2 = mgr.open("agent-b")
        s1.cache["secret"] = "a-only"
        self.assertNotIn("secret", s2.cache)

    def test_getting_an_unknown_session_raises_key_error(self) -> None:
        mgr = SessionManager()
        with self.assertRaises(KeyError):
            mgr.get("nonexistent", agent_id="agent-a")


class ConcurrentAccess(unittest.TestCase):
    def test_many_concurrent_opens_never_collide_or_lose_a_session(self) -> None:
        mgr = SessionManager()
        ids: list[str] = []
        lock = threading.Lock()

        def worker() -> None:
            s = mgr.open("agent-a")
            with lock:
                ids.append(s.session_id)

        threads = [threading.Thread(target=worker) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(ids), 50)
        self.assertEqual(len(set(ids)), 50)  # no duplicate session ids under contention
        self.assertEqual(mgr.active_count(), 50)

    def test_active_agent_ids_reflects_only_currently_open_sessions(self) -> None:
        mgr = SessionManager()
        s = mgr.open("agent-a")
        mgr.open("agent-b")
        self.assertEqual(mgr.active_agent_ids(), frozenset({"agent-a", "agent-b"}))
        mgr.close(s.session_id, agent_id="agent-a")
        self.assertEqual(mgr.active_agent_ids(), frozenset({"agent-b"}))


if __name__ == "__main__":
    unittest.main()
