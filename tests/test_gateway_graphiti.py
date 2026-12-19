"""The gateway contract against a real Graphiti (`graphiti-core`) on a real FalkorDB.

Runs only when `graphiti-core` and `falkordblite` are installed (CI's
`graphiti` job installs both; see .github/workflows/ci.yml). FalkorDB runs
embedded: `falkordblite` starts the FalkorDB server binary in a local process.
Skipped otherwise: a skip here means the Graphiti connector was not qualified by
this run, never that it passed.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import tempfile
import unittest
import uuid

from memorygovfabric.gateway import Capability, ProviderError, ProviderRecord
from memorygovfabric.gateway.graphiti_provider import (GraphitiProvider, installed_version,
                                                     qualified_graphiti_factory)
from tests.gateway_contract import GatewayContract

HAVE_GRAPHITI = (importlib.util.find_spec("graphiti_core") is not None
                 and importlib.util.find_spec("redislite") is not None)
REASON = "needs graphiti-core[falkordblite] installed: Graphiti not qualified by this run"

_TMP = tempfile.mkdtemp(prefix="mf-graphiti-")
_SHARED: GraphitiProvider | None = None


def _provider() -> GraphitiProvider:
    # One embedded FalkorDB server for the module; every test uses fresh
    # namespaces, and each namespace is its own graph.
    global _SHARED
    if _SHARED is None:
        _SHARED = GraphitiProvider(
            qualified_graphiti_factory(falkordb_path=os.path.join(_TMP, "falkor.db")),
            version=installed_version())
    return _SHARED


def tearDownModule() -> None:
    if _SHARED is not None:
        _SHARED.close()
    shutil.rmtree(_TMP, ignore_errors=True)


@unittest.skipUnless(HAVE_GRAPHITI, REASON)
class GraphitiContract(GatewayContract, unittest.TestCase):
    make_provider = staticmethod(_provider)

    def setUp(self) -> None:
        self.namespace_prefix = "t" + uuid.uuid4().hex[:8]
        super().setUp()


@unittest.skipUnless(HAVE_GRAPHITI, REASON)
class GraphitiAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self.p = _provider()
        self.ns = "a" + uuid.uuid4().hex[:8]
        self.p.ensure_namespace(self.ns)

    def tearDown(self) -> None:
        self.p.drop_namespace(self.ns)

    def test_declares_what_it_supports_and_not_cas(self) -> None:
        info = self.p.info()
        self.assertTrue(info.version.startswith("0.32."), info.version)
        self.assertTrue(info.qualified)
        self.assertNotIn(Capability.CAS, info.capabilities)
        self.assertNotIn(Capability.CHANGE_FEED, info.capabilities)
        self.assertNotIn(Capability.NATIVE_PROVENANCE, info.capabilities)
        self.assertTrue(any("lexical" in n for n in info.notes))
        with self.assertRaises(ProviderError) as unsupported:
            self.p.put(self.ns, ProviderRecord("x", "t", 1), expected_revision=1)
        self.assertEqual(unsupported.exception.kind, "unsupported")

    def test_put_is_stored_verbatim_and_is_an_upsert(self) -> None:
        self.assertIsNone(self.p.get(self.ns, "nope"))
        text = "Refunds over 500 EUR need a second approver"
        self.p.put(self.ns, ProviderRecord("m1", text, 1, {"memory_id": "m1"}))
        got = self.p.get(self.ns, "m1")
        assert got is not None
        self.assertEqual((got.external_id, got.text, got.revision, got.metadata),
                         ("m1", text, 1, {"memory_id": "m1"}))
        self.p.put(self.ns, ProviderRecord("m1", "Refunds over 400 EUR need a second approver", 2))
        got = self.p.get(self.ns, "m1")
        assert got is not None
        self.assertEqual((got.text, got.revision), ("Refunds over 400 EUR need a second approver", 2))
        page, _ = self.p.list(self.ns, None, 10)
        self.assertEqual([r.external_id for r in page], ["m1"], "an update must not add a copy")

    def test_delete_is_confirmed_by_a_read_back(self) -> None:
        self.p.put(self.ns, ProviderRecord("m1", "hello world", 1))
        self.assertTrue(self.p.delete(self.ns, "m1"))
        self.assertIsNone(self.p.get(self.ns, "m1"))
        self.assertFalse(self.p.delete(self.ns, "m1"))

    def test_namespaces_are_separate_graphs(self) -> None:
        other = "b" + uuid.uuid4().hex[:8]
        self.p.put(self.ns, ProviderRecord("m1", "acme secret plan", 1))
        try:
            self.assertIsNone(self.p.get(other, "m1"))
            self.assertEqual(self.p.search(other, "acme secret plan", 5), [])
        finally:
            self.p.drop_namespace(other)

    def test_search_is_lexical(self) -> None:
        self.p.put(self.ns, ProviderRecord("m1", "refunds need a second approver", 1))
        self.p.put(self.ns, ProviderRecord("m2", "deploys freeze on fridays", 1))
        hits = [r.external_id for r, _ in self.p.search(self.ns, "refunds approver", 5)]
        self.assertEqual(hits, ["m1"])
        # No shared words, no hit: this is BM25, not embeddings.
        self.assertEqual(self.p.search(self.ns, "reimbursement", 5), [])

    def test_list_pages_through_every_record(self) -> None:
        for i in range(12):
            self.p.put(self.ns, ProviderRecord(f"m{i:02d}", f"record {i}", 1))
        seen: list[str] = []
        cursor = None
        while True:
            page, cursor = self.p.list(self.ns, cursor, 5)
            seen.extend(r.external_id for r in page)
            if cursor is None:
                break
        self.assertEqual(sorted(seen), [f"m{i:02d}" for i in range(12)])

    def test_episode_written_outside_the_gateway_is_listed_not_hidden(self) -> None:
        from datetime import datetime, timezone

        from graphiti_core.nodes import EpisodeType, EpisodicNode

        now = datetime.now(timezone.utc)
        node = EpisodicNode(name="someone else", group_id=self.p._group(self.ns),
                            source=EpisodeType.message, source_description="chat import",
                            content="written straight into graphiti", created_at=now,
                            valid_at=now, entity_edges=[])
        self.p._run(node.save(self.p._driver(self.ns)))
        page, _ = self.p.list(self.ns, None, 10)
        self.assertEqual([(r.external_id, r.revision) for r in page], [(node.uuid, 0)])


class GraphitiWithoutTheLibrary(unittest.TestCase):
    """Runs everywhere: the connector fails clearly when Graphiti is absent or broken."""

    def test_factory_failure_is_a_provider_error(self) -> None:
        async def broken() -> object:
            raise ConnectionError("cannot reach FalkorDB")

        with self.assertRaises(ProviderError) as failed:
            GraphitiProvider(broken, version="0.32.1")
        self.assertEqual(failed.exception.kind, "unavailable")

    def test_unqualified_version_says_so(self) -> None:
        async def nothing() -> object:
            return object()

        p = GraphitiProvider(nothing, version="0.20.0")
        try:
            info = p.info()
        finally:
            p._loop.call_soon_threadsafe(p._loop.stop)
        self.assertFalse(info.qualified)
        self.assertTrue(any("outside the qualified versions" in n for n in info.notes))

    def test_missing_library_names_the_install(self) -> None:
        from importlib import metadata
        from unittest import mock

        def absent(name: str) -> str:
            raise metadata.PackageNotFoundError(name)

        with mock.patch.object(metadata, "version", absent), \
                self.assertRaises(ProviderError) as missing:
            installed_version()
        self.assertIn("pip install", missing.exception.detail)
