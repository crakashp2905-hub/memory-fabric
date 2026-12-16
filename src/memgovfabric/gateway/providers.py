"""The provider interface, the local SQLite provider and a fault-injecting wrapper.

`LocalSQLiteProvider` is the native local adapter: a real store with real
compare-and-swap, used where no third-party provider is wanted. It is *not*
evidence about any third-party provider.

`FaultInjectingProvider` wraps any provider and makes chosen calls fail in the
ways real providers fail: before the effect (timeout, unavailable, rate
limited) or after it (the write landed, the response was lost). It is the
contract-test fake. Results obtained only through it qualify the gateway's
handling of failures, never a real connector.
"""

from __future__ import annotations

__stability__ = "experimental"

import json
import sqlite3
import threading
from collections import deque
from typing import Any, Iterable, Mapping, Protocol, Sequence

from ..vectors import HashingEmbedder, cosine
from .contract import (Capability, ProviderError, ProviderInfo, ProviderRecord,
                       check_id)


class Provider(Protocol):
    """What the gateway needs from an external memory store.

    Every method may raise `ProviderError`. `put` is an upsert keyed by
    `external_id`, so repeating it is safe; with `expected_revision` it is a
    compare-and-swap and must raise `ProviderError("conflict")` on mismatch,
    or `ProviderError("unsupported")` when the provider has no CAS.
    """

    def info(self) -> ProviderInfo: ...

    def health(self) -> dict[str, Any]: ...

    def ensure_namespace(self, namespace: str) -> None: ...

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int: ...

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None: ...

    def delete(self, namespace: str, external_id: str) -> bool: ...

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]: ...

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]: ...


class LocalSQLiteProvider:
    """A local provider in one SQLite file. Namespaces are rows, not containers."""

    NAME = "local-sqlite"

    def __init__(self, path: str = ":memory:", instance: str = "local") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        self._instance = check_id(instance, "instance")
        self._embedder = HashingEmbedder(256)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS records (namespace TEXT NOT NULL, external_id TEXT NOT NULL,"
            " text TEXT NOT NULL, revision INTEGER NOT NULL, metadata TEXT NOT NULL,"
            " PRIMARY KEY (namespace, external_id))")
        self._conn.execute("CREATE TABLE IF NOT EXISTS namespaces (namespace TEXT PRIMARY KEY)")

    def info(self) -> ProviderInfo:
        caps = frozenset(Capability) - {Capability.CHANGE_FEED, Capability.NATIVE_PROVENANCE,
                                        Capability.ACTION_INTERCEPTION}
        return ProviderInfo(self.NAME, sqlite3.sqlite_version, self._instance, caps,
                            qualified=True,
                            notes=("namespaces share one file; isolation is by key, enforced "
                                   "in every query",))

    def health(self) -> dict[str, Any]:
        self._conn.execute("SELECT 1").fetchone()
        return {"ok": True}

    def ensure_namespace(self, namespace: str) -> None:
        check_id(namespace, "namespace")
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO namespaces VALUES (?)", (namespace,))

    def _known(self, namespace: str) -> None:
        row = self._conn.execute("SELECT 1 FROM namespaces WHERE namespace=?", (namespace,)).fetchone()
        if row is None:
            raise ProviderError("not_found", f"namespace {namespace!r}")

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int:
        with self._lock:
            self._known(namespace)
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT revision FROM records WHERE namespace=? AND external_id=?",
                    (namespace, record.external_id)).fetchone()
                current = None if row is None else int(row[0])
                if expected_revision is not None and current != expected_revision:
                    raise ProviderError("conflict", f"expected {expected_revision}, found {current}")
                self._conn.execute(
                    "INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(namespace, external_id)"
                    " DO UPDATE SET text=excluded.text, revision=excluded.revision,"
                    " metadata=excluded.metadata",
                    (namespace, record.external_id, record.text, record.revision,
                     json.dumps(dict(record.metadata), sort_keys=True)))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return record.revision

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None:
        with self._lock:
            self._known(namespace)
            row = self._conn.execute(
                "SELECT external_id, text, revision, metadata FROM records"
                " WHERE namespace=? AND external_id=?", (namespace, external_id)).fetchone()
        return None if row is None else _record(row)

    def delete(self, namespace: str, external_id: str) -> bool:
        with self._lock:
            self._known(namespace)
            cur = self._conn.execute("DELETE FROM records WHERE namespace=? AND external_id=?",
                                     (namespace, external_id))
        return cur.rowcount > 0

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]:
        query = self._embedder.embed(text)
        with self._lock:
            self._known(namespace)
            rows = self._conn.execute(
                "SELECT external_id, text, revision, metadata FROM records WHERE namespace=?",
                (namespace,)).fetchall()
        scored = [(_record(r), cosine(query, self._embedder.embed(str(r[1])))) for r in rows]
        scored.sort(key=lambda pair: (-pair[1], pair[0].external_id))
        return scored[:limit]

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]:
        with self._lock:
            self._known(namespace)
            rows = self._conn.execute(
                "SELECT external_id, text, revision, metadata FROM records"
                " WHERE namespace=? AND external_id > ? ORDER BY external_id LIMIT ?",
                (namespace, cursor or "", size + 1)).fetchall()
        records = [_record(r) for r in rows[:size]]
        return records, (records[-1].external_id if len(rows) > size else None)

    # Out-of-band access, for tests and demos: a writer that bypasses the gateway.
    def write_directly(self, namespace: str, record: ProviderRecord) -> None:
        self.put(namespace, record)


def _record(row: Sequence[Any]) -> ProviderRecord:
    return ProviderRecord(str(row[0]), str(row[1]), int(row[2]), json.loads(str(row[3])))


class FaultInjectingProvider:
    """Wrap a provider and fail scripted calls.

    `plan` maps an operation name (put, get, delete, search, list, health) to a
    queue of faults, consumed one per call:

    - ``"timeout"`` / ``"unavailable"`` / ``"rate_limited"``: fail *before* the
      effect (``applied=False``).
    - ``"timeout_after"``: perform the effect, then report a timeout with
      ``applied=None``: the caller cannot tell whether it happened.
    - ``"ok"``: pass through.
    """

    def __init__(self, inner: Provider, plan: Mapping[str, Iterable[str]] | None = None,
                 drop_capabilities: Iterable[Capability] = ()) -> None:
        self.inner = inner
        self.plan: dict[str, deque[str]] = {k: deque(v) for k, v in (plan or {}).items()}
        self.calls: dict[str, int] = {}
        self._drop = frozenset(drop_capabilities)

    def inject(self, op: str, *faults: str) -> None:
        self.plan.setdefault(op, deque()).extend(faults)

    def _fault(self, op: str) -> str:
        self.calls[op] = self.calls.get(op, 0) + 1
        queue = self.plan.get(op)
        fault = queue.popleft() if queue else "ok"
        if fault in ("timeout", "unavailable"):
            raise ProviderError(fault, f"injected on {op}", applied=False)
        if fault == "rate_limited":
            raise ProviderError("rate_limited", f"injected on {op}", applied=False,
                                retry_after_ms=10)
        return fault

    def info(self) -> ProviderInfo:
        base = self.inner.info()
        return ProviderInfo(base.name, base.version, base.instance,
                            base.capabilities - self._drop, base.qualified, base.notes)

    def health(self) -> dict[str, Any]:
        self._fault("health")
        return self.inner.health()

    def ensure_namespace(self, namespace: str) -> None:
        self.inner.ensure_namespace(namespace)

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int:
        fault = self._fault("put")
        result = self.inner.put(namespace, record, expected_revision)
        if fault == "timeout_after":
            raise ProviderError("timeout", "response lost after the write", applied=None)
        return result

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None:
        self._fault("get")
        return self.inner.get(namespace, external_id)

    def delete(self, namespace: str, external_id: str) -> bool:
        fault = self._fault("delete")
        result = self.inner.delete(namespace, external_id)
        if fault == "timeout_after":
            raise ProviderError("timeout", "response lost after the delete", applied=None)
        return result

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]:
        self._fault("search")
        return self.inner.search(namespace, text, limit)

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]:
        self._fault("list")
        return self.inner.list(namespace, cursor, size)

    def write_directly(self, namespace: str, record: ProviderRecord) -> None:
        """Out-of-band write straight to the wrapped provider, with no faults."""
        self.inner.put(namespace, record)
