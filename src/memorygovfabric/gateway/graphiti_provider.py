"""Zep's Graphiti (the open-source `graphiti-core` library) as a provider.

This connector drives `graphiti_core` over a FalkorDB graph database. It does
not cover Zep Cloud, which has a different API and different guarantees.

Graphiti stores *episodes* (raw content) and, through `add_episode`, asks an
LLM to extract entities and facts from them into a knowledge graph. The gateway
uses only the episode layer:

* What the gateway approved is what is stored. LLM extraction rewrites text
  into facts, so the connector never calls it, exactly as the Mem0 connector
  passes `infer=False`.
* Graphiti's entity/fact graph is therefore **not built from gateway writes**.
  A deployment that wants it runs `add_episode` itself, outside the gateway,
  and reconcile will report those episodes as out of band.

Supported operation matrix (tested end to end against `graphiti-core` on a
real FalkorDB server, `tests/test_gateway_graphiti.py`, versions in
`QUALIFIED_VERSIONS`):

| operation | how | guarantee the gateway relies on |
|---|---|---|
| put | `EpisodicNode(uuid=uuid5(external_id), ...).save(driver)` | `MERGE` on uuid: an upsert, applied when it returns |
| get | `EpisodicNode.get_by_uuid(driver, uuid, group_id=ns)` | read of the current node |
| delete | `Graphiti.remove_episode(uuid, group_id=ns)` | applied when it returns; confirmed by a read-back |
| search | `Graphiti.search_(text, SearchConfig(episode_config=BM25), group_ids=[ns])` | **lexical** (BM25 full text), no embeddings, no lifecycle knowledge |
| list | `EpisodicNode.get_by_group_ids(driver, [ns], limit, uuid_cursor)` | native cursor, by uuid |

**Not supported, and not emulated:** compare-and-swap, change feeds, native
provenance, action interception, semantic (vector) search over episodes.
Revision and metadata ride in the episode's `source_description` as JSON,
because Graphiti 0.32's FalkorDB save query does not persist
`episode_metadata`.

Each namespace is its own FalkorDB graph (Graphiti's `group_id` maps to a
database on FalkorDB), which is the isolation the gateway needs.

Graphiti's API is async; the gateway's is not. The connector owns one event
loop on a private thread and runs every call there, so the FalkorDB client is
always used from the loop that created it.

`graphiti-core` is an optional dependency, imported only by
`qualified_graphiti_factory`.
"""

from __future__ import annotations

__stability__ = "experimental"

import asyncio
import json
import os
import re
import threading
import uuid
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timezone
from typing import Any, Callable, Coroutine

from .contract import Capability, ProviderError, ProviderInfo, ProviderRecord, check_id

QUALIFIED_VERSIONS = ("0.32.",)
"""`graphiti-core` version prefixes the gateway was tested against end to end."""

_NS = uuid.UUID("0b6e3f1a-52c4-5d8e-9a7b-3c2d1e0f9a8b")
_GROUP = re.compile(r"[^A-Za-z0-9_\-]")
_MARK = "memorygovfabric"

GraphitiFactory = Callable[[], Coroutine[Any, Any, Any]]
"""Builds a `graphiti_core.Graphiti` on the connector's event loop."""


class GraphitiProvider:
    NAME = "graphiti"

    def __init__(self, factory: GraphitiFactory, *, version: str, instance: str = "graphiti",
                 prefix: str = "mf_", timeout: float = 30.0) -> None:
        self._version = version
        self._instance = check_id(instance, "instance")
        self.prefix = prefix
        self.timeout = timeout
        self._ready: set[str] = set()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="graphiti-provider",
                                        daemon=True)
        self._thread.start()
        try:
            self._graphiti: Any = self._run(factory(), mutating=False)
        except BaseException:
            self._loop.call_soon_threadsafe(self._loop.stop)
            raise

    def __repr__(self) -> str:
        return f"GraphitiProvider(version={self._version!r}, instance={self._instance!r})"

    def close(self) -> None:
        """Close the Graphiti client and stop the connector's event loop."""
        if self._loop.is_closed():
            return
        try:
            self._run(self._graphiti.close(), mutating=False)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5)
            self._loop.close()

    # --- plumbing ------------------------------------------------------

    def _run(self, coro: Coroutine[Any, Any, Any], *, mutating: bool = False) -> Any:
        """Run one coroutine on the connector's loop; failures become `ProviderError`."""
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout=self.timeout)
        except ProviderError:
            raise
        except FutureTimeout:
            future.cancel()
            raise ProviderError("timeout", f"no answer in {self.timeout}s",
                                applied=None if mutating else False) from None
        except (TimeoutError, ConnectionError) as exc:
            kind = "timeout" if isinstance(exc, TimeoutError) else "unavailable"
            raise ProviderError(kind, f"{type(exc).__name__}: {exc}"[:300],
                                applied=None if mutating else False) from None
        except Exception as exc:  # noqa: BLE001 - a third-party boundary with no error taxonomy
            if type(exc).__name__ == "NodeNotFoundError":
                raise ProviderError("not_found", str(exc)[:300]) from None
            text = f"{type(exc).__name__}: {exc}"[:300]
            kind = "unavailable" if "connect" in text.lower() or "refused" in text.lower() else "invalid"
            raise ProviderError(kind, text, applied=None if mutating else False) from None

    def _group(self, namespace: str) -> str:
        check_id(namespace, "namespace")
        return self.prefix + _GROUP.sub("_", namespace)

    def _driver(self, namespace: str) -> Any:
        return self._graphiti.driver.clone(database=self._group(namespace))

    @staticmethod
    def episode_uuid(external_id: str) -> str:
        return str(uuid.uuid5(_NS, check_id(external_id, "external_id")))

    # --- contract ------------------------------------------------------

    def info(self) -> ProviderInfo:
        qualified = any(self._version.startswith(p) for p in QUALIFIED_VERSIONS)
        caps = frozenset({Capability.READ, Capability.WRITE, Capability.UPDATE, Capability.DELETE,
                          Capability.SEARCH, Capability.LIST, Capability.EXPORT,
                          Capability.DELETE_CONFIRMATION, Capability.TENANT_ISOLATION,
                          Capability.RELIABLE_ACK})
        notes = ["no compare-and-swap: concurrent writers outside the gateway are last-writer-wins",
                 "no change feed: out-of-band changes are found only by reconcile",
                 "search is lexical (BM25 over episodes), not semantic",
                 "episodes only: the gateway never runs LLM extraction, so no entity graph is built"]
        if not qualified:
            notes.append(f"graphiti-core {self._version} is outside the qualified versions "
                         f"{QUALIFIED_VERSIONS}")
        return ProviderInfo(self.NAME, self._version, self._instance, caps, qualified, tuple(notes))

    def health(self) -> dict[str, Any]:
        async def ping() -> Any:
            return await self._graphiti.driver.health_check()

        self._run(ping())
        return {"ok": True, "version": self._version}

    def ensure_namespace(self, namespace: str) -> None:
        if namespace in self._ready:
            return
        driver = self._driver(namespace)
        self._run(driver.build_indices_and_constraints(), mutating=True)
        self._ready.add(namespace)

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int:
        if expected_revision is not None:
            raise ProviderError("unsupported", "Graphiti has no conditional write")
        from graphiti_core.nodes import EpisodeType, EpisodicNode  # optional dependency

        self.ensure_namespace(namespace)
        now = datetime.now(timezone.utc)
        node = EpisodicNode(
            uuid=self.episode_uuid(record.external_id), name=record.external_id,
            group_id=self._group(namespace), source=EpisodeType.text,
            source_description=json.dumps({"by": _MARK, "revision": record.revision,
                                           "metadata": dict(record.metadata)}, sort_keys=True),
            content=record.text, created_at=now, valid_at=now, entity_edges=[])
        self._run(node.save(self._driver(namespace)), mutating=True)
        return record.revision

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None:
        from graphiti_core.nodes import EpisodicNode

        self.ensure_namespace(namespace)
        try:
            node = self._run(EpisodicNode.get_by_uuid(self._driver(namespace),
                                                      self.episode_uuid(external_id),
                                                      group_id=self._group(namespace)))
        except ProviderError as exc:
            if exc.kind == "not_found":
                return None
            raise
        return _record(node)

    def delete(self, namespace: str, external_id: str) -> bool:
        if self.get(namespace, external_id) is None:
            return False
        self._run(self._graphiti.remove_episode(self.episode_uuid(external_id),
                                                group_id=self._group(namespace)), mutating=True)
        return True

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]:
        from graphiti_core.search.search_config import (EpisodeSearchConfig, EpisodeSearchMethod,
                                                        SearchConfig)

        self.ensure_namespace(namespace)
        config = SearchConfig(episode_config=EpisodeSearchConfig(
            search_methods=[EpisodeSearchMethod.bm25]), limit=int(limit))
        results = self._run(self._graphiti.search_(text, config=config,
                                                   group_ids=[self._group(namespace)]))
        scores = list(results.episode_reranker_scores) or [0.0] * len(results.episodes)
        return [(_record(node), float(score)) for node, score in zip(results.episodes, scores)]

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]:
        from graphiti_core.nodes import EpisodicNode

        self.ensure_namespace(namespace)
        nodes = self._run(EpisodicNode.get_by_group_ids(
            self._driver(namespace), [self._group(namespace)], limit=int(size), uuid_cursor=cursor))
        nxt = nodes[-1].uuid if len(nodes) == int(size) and nodes else None
        return [_record(n) for n in nodes], nxt

    def drop_namespace(self, namespace: str) -> None:
        """Delete every node in a namespace's graph. For tests and sandbox teardown."""
        from graphiti_core.nodes import Node

        self._run(Node.delete_by_group_id(self._driver(namespace), self._group(namespace)),
                  mutating=True)
        self._ready.discard(namespace)

    def write_directly(self, namespace: str, record: ProviderRecord) -> None:
        """An out-of-band writer: what a client that bypasses the gateway does."""
        self.put(namespace, record)


def _record(node: Any) -> ProviderRecord:
    """An episode as a provider record.

    An episode the gateway did not write (for example one added with
    `add_episode`) is reported under its own uuid with revision 0, so reconcile
    sees it instead of skipping it.
    """
    try:
        meta = json.loads(node.source_description or "")
    except ValueError:
        meta = None
    if isinstance(meta, dict) and meta.get("by") == _MARK:
        extra = meta.get("metadata")
        return ProviderRecord(str(node.name), str(node.content or ""),
                              int(meta.get("revision") or 0),
                              dict(extra) if isinstance(extra, dict) else {})
    return ProviderRecord(str(node.uuid), str(node.content or ""), 0, {})


def qualified_graphiti_factory(*, falkordb_path: str | None = None, host: str = "localhost",
                               port: int = 6379) -> GraphitiFactory:
    """The configuration the connector was qualified with: Graphiti over FalkorDB.

    `falkordb_path` runs FalkorDB embedded (`falkordblite`, the same server
    binary in a local process); otherwise the driver connects to `host:port`
    without authentication. A deployment whose FalkorDB needs credentials
    writes its own factory and builds the `FalkorDriver` itself.
    Graphiti's constructor requires LLM, embedder and reranker clients. The
    connector never calls them, so they point at an unroutable loopback port and
    an accidental call fails instead of reaching a paid API. Telemetry is turned
    off before `graphiti_core` is imported. Needs
    `pip install "graphiti-core[falkordblite]"`.
    """
    os.environ["GRAPHITI_TELEMETRY_ENABLED"] = "false"

    async def build() -> Any:
        from graphiti_core import Graphiti
        from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
        from graphiti_core.driver.falkordb_driver import FalkorDriver
        from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
        from graphiti_core.llm_client import LLMConfig, OpenAIClient

        if falkordb_path is not None:
            from redislite.async_falkordb_client import AsyncFalkorDB

            driver = FalkorDriver(falkor_db=AsyncFalkorDB(falkordb_path))
        else:
            driver = FalkorDriver(host=host, port=port)
        never_called = {"api_key": "unused-never-called", "base_url": "http://127.0.0.1:9/v1"}
        unused = LLMConfig(**never_called)
        return Graphiti(
            graph_driver=driver, llm_client=OpenAIClient(config=unused),
            embedder=OpenAIEmbedder(config=OpenAIEmbedderConfig(**never_called)),
            cross_encoder=OpenAIRerankerClient(config=unused))

    return build


def installed_version() -> str:
    """The installed `graphiti-core` version, or raise `ProviderError("unavailable")`."""
    from importlib import metadata

    try:
        return metadata.version("graphiti-core")
    except metadata.PackageNotFoundError:
        raise ProviderError("unavailable", "graphiti-core is not installed: "
                            "pip install \"graphiti-core[falkordblite]\"") from None
