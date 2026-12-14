"""Mem0 (the open-source `mem0ai` library) as a provider.

This connector drives the `mem0.Memory` object, not the hosted Mem0 Platform:
the Platform has a different API and different guarantees and is not covered.
It is a separate connector from `QdrantProvider` even when Mem0 itself stores
its vectors in Qdrant, because what the gateway can rely on is what Mem0's API
promises, not what its backing store does.

Supported operation matrix (tested end to end against `mem0ai` with a real
Qdrant vector store, `tests/test_gateway_mem0.py`, versions in
`QUALIFIED_VERSIONS`):

| operation | how | guarantee the gateway relies on |
|---|---|---|
| put (new) | `Memory.add(text, user_id=ns, metadata=..., infer=False)` | stored verbatim, no LLM call, readable when it returns |
| put (existing) | `Memory.update(id, text, metadata=...)` | text replaced and re-embedded; metadata *merged* |
| get | `Memory.get_all(filters={user_id, mf_external_id})` | lookup by the connector's metadata key |
| delete | `Memory.delete(id)` | applied when it returns; confirmed by a read-back |
| search | `Memory.search(text, filters={user_id}, top_k, threshold=0)` | similarity only, no lifecycle knowledge |
| list | `Memory.get_all(filters={user_id}, top_k=cap)`, paged in the connector | **emulated**: Mem0 OSS has no cursor |

**What differs from Qdrant, and is not papered over:**

* Mem0 chooses the memory id. The gateway's `external_id` lives in metadata
  (`mf_external_id`) and every read is a filtered lookup. Two memories with the
  same `mf_external_id` (a writer bypassing the gateway can make them) are
  reported as an `invalid` error, never silently collapsed.
* There is no compare-and-swap, no change feed and no native provenance. Mem0
  keeps its own history table; that is Mem0's audit, not ours.
* `add` with the default `infer=True` asks an LLM to rewrite the text into
  "facts". The gateway always passes `infer=False`: what was approved is what is
  stored. The qualified configuration points the LLM at an unroutable loopback
  address, so an accidental inference call fails instead of reaching a paid API.
* `list` has no cursor in the OSS API. The connector reads up to `list_cap`
  records, sorts them by id and pages over that in memory. A namespace holding
  `list_cap` or more is refused (`unsupported`) rather than silently truncated,
  so reconcile can never report "clean" over records it did not see.
* Mem0 sends usage telemetry by default. `qualified_memory_factory` turns it off
  before importing `mem0`; a factory you write yourself must do the same.

Each namespace gets its own Mem0 `Memory` over its own vector collection
(tenant isolation), and every call also filters on `user_id=namespace`.

`mem0ai` is an optional dependency. Nothing in this module imports it until
`qualified_memory_factory` builds a `Memory`; a deployment can instead pass any
factory returning an object with the same methods.
"""

from __future__ import annotations

__stability__ = "experimental"

import os
import re
from typing import Any, Callable, Mapping

from .contract import Capability, ProviderError, ProviderInfo, ProviderRecord, check_id

QUALIFIED_VERSIONS = ("2.2.",)
"""`mem0ai` version prefixes the gateway was tested against end to end."""

_EXTERNAL = "mf_external_id"
_REVISION = "mf_revision"
_META = "mf_metadata"
_COLLECTION = re.compile(r"[^A-Za-z0-9_\-]")

MemoryFactory = Callable[[str], Any]
"""Builds a Mem0 `Memory` for one vector collection name."""


class Mem0Provider:
    NAME = "mem0"

    def __init__(self, factory: MemoryFactory, *, version: str, instance: str = "mem0",
                 prefix: str = "mf_mem0_", list_cap: int = 10_000) -> None:
        if list_cap < 1:
            raise ValueError("list_cap must be at least 1")
        self._factory = factory
        self._version = version
        self._instance = check_id(instance, "instance")
        self.prefix = prefix
        self.list_cap = list_cap
        self._memories: dict[str, Any] = {}

    def __repr__(self) -> str:
        return f"Mem0Provider(version={self._version!r}, instance={self._instance!r})"

    # --- plumbing ------------------------------------------------------

    def _collection(self, namespace: str) -> str:
        check_id(namespace, "namespace")
        return self.prefix + _COLLECTION.sub("_", namespace)

    def _memory(self, namespace: str) -> Any:
        if namespace not in self._memories:
            self.ensure_namespace(namespace)
        return self._memories[namespace]

    @staticmethod
    def _call(fn: Callable[[], Any], *, mutating: bool = False) -> Any:
        """Run one Mem0 call and translate its failures into `ProviderError`.

        Mem0 raises whatever its vector store or embedder raises; there is no
        error taxonomy to map from. Connection failures are `unavailable`;
        everything else is `invalid`. A failure during a write may come after
        the effect, so its `applied` is unknown.
        """
        try:
            return fn()
        except ProviderError:
            raise
        except (TimeoutError, ConnectionError) as exc:
            kind = "timeout" if isinstance(exc, TimeoutError) else "unavailable"
            raise ProviderError(kind, f"{type(exc).__name__}: {exc}"[:300],
                                applied=None if mutating else False) from None
        except Exception as exc:  # noqa: BLE001 - a third-party boundary with no error taxonomy
            text = f"{type(exc).__name__}: {exc}"[:300]
            kind = "unavailable" if "connect" in text.lower() or "refused" in text.lower() else "invalid"
            raise ProviderError(kind, text, applied=None if mutating else False) from None

    def _find(self, namespace: str, external_id: str) -> dict[str, Any] | None:
        check_id(external_id, "external_id")
        memory = self._memory(namespace)
        body = self._call(lambda: memory.get_all(
            filters={"user_id": namespace, _EXTERNAL: external_id}, top_k=2))
        hits = list((body or {}).get("results", []))
        if len(hits) > 1:
            raise ProviderError("invalid", f"{len(hits)} Mem0 memories carry {_EXTERNAL}="
                                           f"{external_id!r}; remove the duplicate written "
                                           "outside the gateway, then reconcile")
        return hits[0] if hits else None

    # --- contract ------------------------------------------------------

    def info(self) -> ProviderInfo:
        qualified = any(self._version.startswith(p) for p in QUALIFIED_VERSIONS)
        caps = frozenset({Capability.READ, Capability.WRITE, Capability.UPDATE, Capability.DELETE,
                          Capability.SEARCH, Capability.LIST, Capability.EXPORT,
                          Capability.DELETE_CONFIRMATION, Capability.TENANT_ISOLATION,
                          Capability.RELIABLE_ACK})
        notes = ["no compare-and-swap: concurrent writers outside the gateway are last-writer-wins",
                 "no change feed: out-of-band changes are found only by reconcile",
                 f"list is emulated over get_all and refused at {self.list_cap} records",
                 "Mem0 assigns ids; external ids are a metadata lookup"]
        if not qualified:
            notes.append(f"mem0ai {self._version} is outside the qualified versions "
                         f"{QUALIFIED_VERSIONS}")
        return ProviderInfo(self.NAME, self._version, self._instance, caps, qualified, tuple(notes))

    def health(self) -> dict[str, Any]:
        return {"ok": True, "version": self._version, "namespaces_open": len(self._memories)}

    def ensure_namespace(self, namespace: str) -> None:
        if namespace in self._memories:
            return
        collection = self._collection(namespace)
        self._memories[namespace] = self._call(lambda: self._factory(collection), mutating=True)

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int:
        if expected_revision is not None:
            raise ProviderError("unsupported", "Mem0 has no conditional write")
        memory = self._memory(namespace)
        metadata = {_EXTERNAL: record.external_id, _REVISION: record.revision,
                    _META: dict(record.metadata)}
        existing = self._find(namespace, record.external_id)
        if existing is None:
            self._call(lambda: memory.add(record.text, user_id=namespace, metadata=metadata,
                                          infer=False), mutating=True)
        else:
            self._call(lambda: memory.update(existing["id"], record.text, metadata=metadata),
                       mutating=True)
        return record.revision

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None:
        hit = self._find(namespace, external_id)
        return None if hit is None else _record(hit)

    def delete(self, namespace: str, external_id: str) -> bool:
        hit = self._find(namespace, external_id)
        if hit is None:
            return False
        memory = self._memory(namespace)
        self._call(lambda: memory.delete(hit["id"]), mutating=True)
        return True

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]:
        memory = self._memory(namespace)
        body = self._call(lambda: memory.search(text, filters={"user_id": namespace},
                                                top_k=int(limit), threshold=0.0))
        return [(_record(hit), float(hit.get("score") or 0.0))
                for hit in (body or {}).get("results", [])]

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]:
        memory = self._memory(namespace)
        body = self._call(lambda: memory.get_all(filters={"user_id": namespace},
                                                 top_k=self.list_cap))
        hits = sorted((body or {}).get("results", []), key=lambda h: str(h.get("id")))
        if len(hits) >= self.list_cap:
            raise ProviderError("unsupported", f"namespace holds {self.list_cap} or more Mem0 "
                                               "memories; Mem0 OSS cannot page past list_cap")
        start = int(cursor) if cursor else 0
        page = hits[start:start + int(size)]
        nxt = start + len(page)
        return [_record(h) for h in page], (str(nxt) if nxt < len(hits) else None)

    def drop_namespace(self, namespace: str) -> None:
        """Delete every memory in a namespace. For tests and sandbox teardown."""
        memory = self._memory(namespace)
        self._call(lambda: memory.delete_all(user_id=namespace), mutating=True)

    def write_directly(self, namespace: str, record: ProviderRecord) -> None:
        """An out-of-band writer: what a client that bypasses the gateway does."""
        self.put(namespace, record)


def _record(hit: Mapping[str, Any]) -> ProviderRecord:
    """A Mem0 memory as a provider record.

    A memory written outside the gateway carries no `mf_external_id`; it is
    reported under Mem0's own id with revision 0, so reconcile sees it as an
    unknown record instead of skipping it.
    """
    metadata = dict(hit.get("metadata") or {})
    external = metadata.get(_EXTERNAL) or str(hit.get("id", ""))
    extra = metadata.get(_META)
    return ProviderRecord(str(external), str(hit.get("memory", "")),
                          int(metadata.get(_REVISION) or 0),
                          dict(extra) if isinstance(extra, Mapping) else {})


def qualified_memory_factory(*, qdrant_host: str, qdrant_port: int, history_db_path: str,
                             embedder_model: str = "BAAI/bge-small-en-v1.5",
                             dims: int = 384) -> MemoryFactory:
    """The configuration the connector was qualified with: Qdrant + local fastembed.

    No paid API is involved. The LLM entry is required by Mem0's config but is
    never called with `infer=False`; it points at an unroutable loopback port so
    an accidental call fails loudly. Telemetry is turned off before `mem0` is
    imported. Needs `pip install mem0ai fastembed`.
    """
    os.environ["MEM0_TELEMETRY"] = "False"

    def build(collection: str) -> Any:
        from mem0 import Memory  # optional dependency, imported only here

        return Memory.from_config({
            "vector_store": {"provider": "qdrant", "config": {
                "host": qdrant_host, "port": qdrant_port, "collection_name": collection,
                "embedding_model_dims": dims}},
            "embedder": {"provider": "fastembed", "config": {"model": embedder_model}},
            "llm": {"provider": "openai", "config": {
                "model": "not-called", "api_key": "unused-infer-false",
                "openai_base_url": "http://127.0.0.1:9/v1"}},
            "history_db_path": history_db_path,
        })

    return build


def installed_version() -> str:
    """The installed `mem0ai` version, or raise `ProviderError("unavailable")`."""
    from importlib import metadata

    try:
        return metadata.version("mem0ai")
    except metadata.PackageNotFoundError:
        raise ProviderError("unavailable", "mem0ai is not installed: pip install mem0ai fastembed"
                            ) from None
