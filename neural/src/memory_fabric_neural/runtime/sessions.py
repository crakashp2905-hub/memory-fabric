"""Concurrent session isolation (checklist 3.1, NMO-027): 'isolate concurrent agents, model
sessions and KV caches.' A NeuralRuntime instance holds fixed weights but no per-call mutable
state (reference_backend.py's _do_forward only ever reads self._embedding/_layer_weights), so
nothing here needs to lock the runtime itself -- what needs isolating is *session-scoped*
state a real backend's KV cache would hold: each session gets its own opaque state dict, and
one session can never see or corrupt another's."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field


@dataclass
class ModelSession:
    """One agent's exclusive slice of session-scoped state. `cache` stands in for whatever a
    real backend's KV cache would hold; the reference backend never populates it (it has no
    cache to isolate), but the isolation contract -- one session cannot read or write another's
    `cache` -- is what this class and SessionManager enforce regardless of backend."""

    session_id: str
    agent_id: str
    cache: dict = field(default_factory=dict)
    closed: bool = False


class SessionAlreadyClosedError(RuntimeError):
    pass


class ForeignSessionAccessError(PermissionError):
    """Raised when code tries to touch a session under an agent_id that didn't open it."""


class SessionManager:
    """Owns the live ModelSession objects for one NeuralRuntime. Thread-safe: concurrent
    agents opening/closing/using sessions never interleave into a torn state."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, ModelSession] = {}

    def open(self, agent_id: str) -> ModelSession:
        with self._lock:
            session = ModelSession(session_id=str(uuid.uuid4()), agent_id=agent_id)
            self._sessions[session.session_id] = session
            return session

    def get(self, session_id: str, *, agent_id: str) -> ModelSession:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(f"no such session {session_id!r}")
            if session.agent_id != agent_id:
                raise ForeignSessionAccessError(
                    f"session {session_id!r} belongs to agent {session.agent_id!r}, "
                    f"not {agent_id!r}"
                )
            if session.closed:
                raise SessionAlreadyClosedError(session_id)
            return session

    def close(self, session_id: str, *, agent_id: str) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return  # idempotent, matches NeuralRuntime.unload()'s own idempotence
            if session.agent_id != agent_id:
                raise ForeignSessionAccessError(
                    f"session {session_id!r} belongs to agent {session.agent_id!r}, "
                    f"not {agent_id!r}"
                )
            session.closed = True
            del self._sessions[session_id]

    def active_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def active_agent_ids(self) -> frozenset[str]:
        with self._lock:
            return frozenset(s.agent_id for s in self._sessions.values())
