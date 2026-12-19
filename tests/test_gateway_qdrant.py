"""The gateway contract against a real Qdrant server.

Runs only when `MF_TEST_QDRANT_URL` points at a running server (CI starts one;
see the `qdrant` job in .github/workflows/ci.yml). Skipped otherwise: a skip
here means the connector was not qualified by this run, never that it passed.
"""

from __future__ import annotations

import os
import unittest
import uuid

from memorygovfabric.gateway import Capability, ProviderError, ProviderRecord, QdrantProvider
from tests.gateway_contract import GatewayContract

URL = os.environ.get("MF_TEST_QDRANT_URL", "")


def _provider() -> QdrantProvider:
    return QdrantProvider(URL, timeout=10.0)


@unittest.skipUnless(URL, "MF_TEST_QDRANT_URL not set: no real Qdrant server for this run")
class QdrantContract(GatewayContract, unittest.TestCase):
    make_provider = staticmethod(_provider)

    def setUp(self) -> None:
        # A fresh pair of collections per test, so runs never see each other.
        self.namespace_prefix = "t" + uuid.uuid4().hex[:8]
        super().setUp()


@unittest.skipUnless(URL, "MF_TEST_QDRANT_URL not set: no real Qdrant server for this run")
class QdrantAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self.p = _provider()
        self.ns = "a" + uuid.uuid4().hex[:8]
        self.p.ensure_namespace(self.ns)

    def tearDown(self) -> None:
        self.p.drop_namespace(self.ns)

    def test_declares_what_it_supports_and_not_cas(self) -> None:
        info = self.p.info()
        self.assertTrue(info.version.startswith("1.15."), info.version)
        self.assertTrue(info.qualified)
        self.assertNotIn(Capability.CAS, info.capabilities)
        self.assertNotIn(Capability.CHANGE_FEED, info.capabilities)
        with self.assertRaises(ProviderError) as unsupported:
            self.p.put(self.ns, ProviderRecord("x", "t", 1), expected_revision=1)
        self.assertEqual(unsupported.exception.kind, "unsupported")

    def test_put_get_delete_and_absent_reads(self) -> None:
        self.assertIsNone(self.p.get(self.ns, "nope"))
        self.p.put(self.ns, ProviderRecord("m1", "hello world", 1, {"memory_id": "m1"}))
        got = self.p.get(self.ns, "m1")
        assert got is not None
        self.assertEqual((got.external_id, got.text, got.revision), ("m1", "hello world", 1))
        self.assertTrue(self.p.delete(self.ns, "m1"))
        self.assertIsNone(self.p.get(self.ns, "m1"))
        self.assertFalse(self.p.delete(self.ns, "m1"))

    def test_list_pages_through_every_record(self) -> None:
        for i in range(25):
            self.p.put(self.ns, ProviderRecord(f"m{i:02d}", f"record {i}", 1))
        seen: list[str] = []
        cursor = None
        while True:
            page, cursor = self.p.list(self.ns, cursor, 10)
            seen.extend(r.external_id for r in page)
            if cursor is None:
                break
        self.assertEqual(sorted(seen), [f"m{i:02d}" for i in range(25)])

    def test_missing_collection_is_an_error_not_an_empty_answer(self) -> None:
        with self.assertRaises(ProviderError) as missing:
            self.p.search("nosuch" + uuid.uuid4().hex[:6], "x", 3)
        self.assertEqual(missing.exception.kind, "not_found")

    def test_unreachable_server_is_unavailable(self) -> None:
        dead = QdrantProvider("http://127.0.0.1:9", timeout=1.0)
        with self.assertRaises(ProviderError) as down:
            dead.health()
        self.assertEqual(down.exception.kind, "unavailable")


if __name__ == "__main__":
    unittest.main()
