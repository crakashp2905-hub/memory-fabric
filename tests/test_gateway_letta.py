"""The gateway contract against a real Letta server.

Runs only when `MF_TEST_LETTA_URL` points at a running Letta server and
`fastembed` is installed (CI's `letta` job does both; see
.github/workflows/ci.yml). Letta embeds every passage by calling an embedding
endpoint; here that is `tests/local_embeddings_server.py`, a local model behind
the OpenAI embeddings format. Skipped otherwise: a skip here means the Letta
connector was not qualified by this run, never that it passed.
"""

from __future__ import annotations

import importlib.util
import os
import unittest
import uuid

from memorygovfabric.gateway import Capability, ProviderError, ProviderRecord
from memorygovfabric.gateway.letta_provider import LettaProvider
from tests.gateway_contract import GatewayContract

URL = os.environ.get("MF_TEST_LETTA_URL", "")
HAVE_EMBEDDER = importlib.util.find_spec("fastembed") is not None
REASON = "needs MF_TEST_LETTA_URL and fastembed: Letta not qualified by this run"

_EMBEDDINGS = None


def setUpModule() -> None:
    global _EMBEDDINGS
    if URL and HAVE_EMBEDDER:
        from tests.local_embeddings_server import EmbeddingsServer

        _EMBEDDINGS = EmbeddingsServer().start()


def tearDownModule() -> None:
    if _EMBEDDINGS is not None:
        _EMBEDDINGS.stop()


def _provider() -> LettaProvider:
    from tests.local_embeddings_server import DIM, MODEL

    assert _EMBEDDINGS is not None
    return LettaProvider(URL, prefix="mf" + uuid.uuid4().hex[:6] + "_", embedding={
        "embedding_endpoint_type": "openai", "embedding_endpoint": _EMBEDDINGS.url,
        "embedding_model": MODEL, "embedding_dim": DIM, "embedding_chunk_size": 300})


@unittest.skipUnless(URL and HAVE_EMBEDDER, REASON)
class LettaContract(GatewayContract, unittest.TestCase):
    make_provider = staticmethod(_provider)

    def setUp(self) -> None:
        self.namespace_prefix = "t" + uuid.uuid4().hex[:8]
        super().setUp()


@unittest.skipUnless(URL and HAVE_EMBEDDER, REASON)
class LettaAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self.p = _provider()
        self.ns = "a" + uuid.uuid4().hex[:8]
        self.p.ensure_namespace(self.ns)

    def tearDown(self) -> None:
        self.p.drop_namespace(self.ns)

    def test_declares_what_it_supports_and_not_cas(self) -> None:
        info = self.p.info()
        self.assertTrue(info.version.startswith("0.16."), info.version)
        self.assertTrue(info.qualified)
        self.assertNotIn(Capability.CAS, info.capabilities)
        self.assertNotIn(Capability.CHANGE_FEED, info.capabilities)
        self.assertTrue(any("not atomic" in n for n in info.notes))
        with self.assertRaises(ProviderError) as unsupported:
            self.p.put(self.ns, ProviderRecord("x", "t", 1), expected_revision=1)
        self.assertEqual(unsupported.exception.kind, "unsupported")

    def test_put_is_stored_verbatim_and_update_leaves_one_copy(self) -> None:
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
        self.assertEqual([r.external_id for r in page], ["m1"], "an update must not leave a copy")

    def test_an_interrupted_update_leaves_an_older_copy_and_get_returns_the_newer(self) -> None:
        agent = self.p._agent(self.ns)
        for rev in (1, 2):
            self.p._call("POST", f"/v1/agents/{agent}/archival-memory",
                         {"text": f"revision {rev}", "tags": ["mf:id:m1", f"mf:rev:{rev}"]})
        got = self.p.get(self.ns, "m1")
        assert got is not None
        self.assertEqual((got.text, got.revision), ("revision 2", 2))
        self.p.put(self.ns, ProviderRecord("m1", "revision 3", 3))
        page, _ = self.p.list(self.ns, None, 10)
        self.assertEqual([(r.text, r.revision) for r in page], [("revision 3", 3)])

    def test_same_revision_duplicates_are_an_error_not_a_guess(self) -> None:
        agent = self.p._agent(self.ns)
        for text in ("first copy", "second copy"):
            self.p._call("POST", f"/v1/agents/{agent}/archival-memory",
                         {"text": text, "tags": ["mf:id:dup", "mf:rev:1"]})
        with self.assertRaises(ProviderError) as dup:
            self.p.get(self.ns, "dup")
        self.assertEqual(dup.exception.kind, "invalid")

    def test_delete_is_confirmed_by_a_read_back(self) -> None:
        self.p.put(self.ns, ProviderRecord("m1", "hello world", 1))
        self.assertTrue(self.p.delete(self.ns, "m1"))
        self.assertIsNone(self.p.get(self.ns, "m1"))
        self.assertFalse(self.p.delete(self.ns, "m1"))

    def test_namespaces_are_separate_agents(self) -> None:
        other = "b" + uuid.uuid4().hex[:8]
        self.p.put(self.ns, ProviderRecord("m1", "acme secret plan", 1))
        try:
            self.assertNotEqual(self.p._agent(self.ns), self.p._agent(other))
            self.assertIsNone(self.p.get(other, "m1"))
            self.assertEqual(self.p.search(other, "acme secret plan", 5), [])
        finally:
            self.p.drop_namespace(other)

    def test_search_is_semantic_and_embeddings_are_really_computed(self) -> None:
        assert _EMBEDDINGS is not None
        before = _EMBEDDINGS.calls
        self.p.put(self.ns, ProviderRecord("m1", "refunds need a second approver", 1))
        self.p.put(self.ns, ProviderRecord("m2", "deploys freeze on fridays", 1))
        hits = [r.external_id for r, _ in self.p.search(self.ns, "reimbursement sign-off", 2)]
        self.assertEqual(hits[0], "m1", "no shared words: only an embedding finds this")
        self.assertGreater(_EMBEDDINGS.calls, before)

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

    def test_passage_written_outside_the_gateway_is_listed_not_hidden(self) -> None:
        agent = self.p._agent(self.ns)
        made = self.p._call("POST", f"/v1/agents/{agent}/archival-memory",
                            {"text": "the agent stored this itself"})
        page, _ = self.p.list(self.ns, None, 10)
        self.assertEqual([(r.external_id, r.revision) for r in page], [(made[0]["id"], 0)])


class LettaTransport(unittest.TestCase):
    """Runs everywhere: construction refuses unsafe configurations."""

    EMB = {"embedding_endpoint_type": "openai", "embedding_endpoint": "http://127.0.0.1:1/v1",
           "embedding_model": "m", "embedding_dim": 8}

    def test_refuses_credentials_in_url_and_token_over_plain_http(self) -> None:
        with self.assertRaises(ValueError):
            LettaProvider("http://user:pw@letta.internal", embedding=self.EMB)
        with self.assertRaises(ValueError):
            LettaProvider("http://letta.internal", embedding=self.EMB, token="t")
        with self.assertRaises(ValueError):
            LettaProvider("https://letta.internal", embedding=self.EMB,
                          allowed_hosts={"other.internal"})
        LettaProvider("http://127.0.0.1:8283", embedding=self.EMB, token="t")

    def test_refuses_an_incomplete_embedding_config(self) -> None:
        with self.assertRaises(ValueError):
            LettaProvider("http://127.0.0.1:8283", embedding={"embedding_model": "m"})

    def test_unreachable_server_is_a_retryable_error_with_nothing_applied(self) -> None:
        # Linux refuses a closed port at once (unavailable); Windows retries the
        # connection until the timeout (timeout). Both are retryable, neither applied.
        p = LettaProvider("http://127.0.0.1:9", embedding=self.EMB, timeout=2.0)
        with self.assertRaises(ProviderError) as failed:
            p.health()
        self.assertIn(failed.exception.kind, ("unavailable", "timeout"))
        self.assertTrue(failed.exception.retryable)
        self.assertIs(failed.exception.applied, False)
