"""The gateway contract against a real Mem0 (`mem0ai`) over a real Qdrant server.

Runs only when `mem0ai` and `fastembed` are installed and `MF_TEST_QDRANT_URL`
points at a running Qdrant (CI's `mem0` job does both; see
.github/workflows/ci.yml). Skipped otherwise: a skip here means the Mem0
connector was not qualified by this run, never that it passed.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import tempfile
import unittest
import urllib.parse
import uuid

from memorygovfabric.gateway import Capability, ProviderError, ProviderRecord
from memorygovfabric.gateway.mem0_provider import (Mem0Provider, installed_version,
                                                 qualified_memory_factory)
from tests.gateway_contract import GatewayContract

URL = os.environ.get("MF_TEST_QDRANT_URL", "")
HAVE_MEM0 = (importlib.util.find_spec("mem0") is not None
             and importlib.util.find_spec("fastembed") is not None)
REASON = "needs mem0ai + fastembed installed and MF_TEST_QDRANT_URL: Mem0 not qualified by this run"

_TMP = tempfile.mkdtemp(prefix="mf-mem0-")
_FACTORY = None


def _provider() -> Mem0Provider:
    global _FACTORY
    if _FACTORY is None:
        parts = urllib.parse.urlsplit(URL)
        _FACTORY = qualified_memory_factory(
            qdrant_host=parts.hostname or "127.0.0.1", qdrant_port=parts.port or 6333,
            history_db_path=os.path.join(_TMP, "history.db"))
    # A fresh collection prefix per provider, so runs never see each other.
    return Mem0Provider(_FACTORY, version=installed_version(),
                        prefix="mf_mem0_" + uuid.uuid4().hex[:6] + "_")


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


@unittest.skipUnless(URL and HAVE_MEM0, REASON)
class Mem0Contract(GatewayContract, unittest.TestCase):
    make_provider = staticmethod(_provider)

    def setUp(self) -> None:
        self.namespace_prefix = "t" + uuid.uuid4().hex[:8]
        super().setUp()


@unittest.skipUnless(URL and HAVE_MEM0, REASON)
class Mem0Adapter(unittest.TestCase):
    def setUp(self) -> None:
        self.p = _provider()
        self.ns = "a" + uuid.uuid4().hex[:8]
        self.p.ensure_namespace(self.ns)

    def tearDown(self) -> None:
        self.p.drop_namespace(self.ns)

    def test_declares_what_it_supports_and_not_cas(self) -> None:
        info = self.p.info()
        self.assertTrue(info.version.startswith("2.2."), info.version)
        self.assertTrue(info.qualified)
        self.assertNotIn(Capability.CAS, info.capabilities)
        self.assertNotIn(Capability.CHANGE_FEED, info.capabilities)
        self.assertNotIn(Capability.NATIVE_PROVENANCE, info.capabilities)
        with self.assertRaises(ProviderError) as unsupported:
            self.p.put(self.ns, ProviderRecord("x", "t", 1), expected_revision=1)
        self.assertEqual(unsupported.exception.kind, "unsupported")

    def test_put_is_stored_verbatim_and_update_replaces_text_and_revision(self) -> None:
        self.assertIsNone(self.p.get(self.ns, "nope"))
        text = "Refunds over 500 EUR need a second approver"
        self.p.put(self.ns, ProviderRecord("m1", text, 1, {"memory_id": "m1"}))
        got = self.p.get(self.ns, "m1")
        assert got is not None
        # infer=False: the text is not rewritten by an LLM.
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

    def test_namespaces_are_separate_collections(self) -> None:
        other = "b" + uuid.uuid4().hex[:8]
        self.p.put(self.ns, ProviderRecord("m1", "acme secret plan", 1))
        try:
            self.assertIsNone(self.p.get(other, "m1"))
            self.assertEqual(self.p.search(other, "acme secret plan", 5), [])
        finally:
            self.p.drop_namespace(other)

    def test_list_pages_through_every_record_and_refuses_past_its_cap(self) -> None:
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
        capped = Mem0Provider(self.p._factory, version=installed_version(),
                              prefix=self.p.prefix, list_cap=12)
        with self.assertRaises(ProviderError) as refused:
            capped.list(self.ns, None, 5)
        self.assertEqual(refused.exception.kind, "unsupported")

    def test_out_of_band_memory_without_our_id_is_listed_not_hidden(self) -> None:
        memory = self.p._memory(self.ns)
        memory.add("written straight into mem0", user_id=self.ns, infer=False)
        page, _ = self.p.list(self.ns, None, 10)
        self.assertEqual(len(page), 1)
        self.assertEqual(page[0].revision, 0)
        self.assertEqual(page[0].text, "written straight into mem0")

    def test_duplicate_external_ids_are_an_error_not_a_guess(self) -> None:
        memory = self.p._memory(self.ns)
        for text in ("first copy", "second copy"):
            memory.add(text, user_id=self.ns, infer=False,
                       metadata={"mf_external_id": "dup", "mf_revision": 1})
        with self.assertRaises(ProviderError) as dup:
            self.p.get(self.ns, "dup")
        self.assertEqual(dup.exception.kind, "invalid")
        self.assertIn("duplicate", dup.exception.detail)


class Mem0WithoutTheLibrary(unittest.TestCase):
    """Runs everywhere: the connector fails clearly when Mem0 is absent or broken."""

    def test_factory_failure_is_a_provider_error(self) -> None:
        def broken(collection: str) -> object:
            raise ConnectionError(f"cannot reach the vector store for {collection}")

        p = Mem0Provider(broken, version="2.2.1")
        with self.assertRaises(ProviderError) as failed:
            p.get("acme", "m1")
        self.assertEqual(failed.exception.kind, "unavailable")

    def test_unqualified_version_says_so(self) -> None:
        info = Mem0Provider(lambda c: object(), version="1.0.0").info()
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
        self.assertIn("pip install mem0ai", missing.exception.detail)
