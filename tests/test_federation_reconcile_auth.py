"""`/federation/reconcile` answers only a store that proves it holds the peer's key (CP14-05).

It used to accept any caller that named a registered store id, and the reply
carried retraction ids, memory ids, sequences and the acting agent. A store id
is not a secret, so naming one is not authentication.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from memorygovfabric.transport import (HttpTransport, Peer, PeerRegistry, TransportError, serve,
                                     sign_body)

from tests.test_federation_transport import FederationCase


class ReconcileAuthentication(FederationCase):
    def setUp(self) -> None:
        super().setUp()
        self.key = b"a-shared-key-between-origin-and-alice"
        self.alice_registry = PeerRegistry({self.origin.store_id: Peer(self.origin.store_id,
                                                                       "unused", self.key)})
        self.served = serve(self.alice, self.alice_registry)
        self.addCleanup(self.served.close)
        self.origin_registry = PeerRegistry({self.alice.store_id: Peer(
            self.alice.store_id, self.served.endpoint, self.key)})
        imported = self.imports[self.alice.store_id]
        self.alice.request_retraction(imported, reason="r", recipients=[self.bob.store_id],
                                      actor="ag_a")
        self.head = self.alice.log.head_seq

    def post(self, body: dict) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.served.endpoint + "/federation/reconcile", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    def test_naming_a_registered_peer_without_a_signature_is_refused(self) -> None:
        status, payload = self.post({"store_id": self.origin.store_id, "since_sequence": -1})
        self.assertEqual(status, 401)
        self.assertEqual(list(payload), ["rejection_code"])
        self.assertNotIn("retractions", payload)

    def test_every_refusal_is_the_same_reply(self) -> None:
        asked = {"store_id": self.origin.store_id, "since_sequence": -1}
        replies = [
            self.post({"store_id": "st_" + "Q" * 26, "since_sequence": -1}),   # unknown peer
            self.post(asked),                                                    # no signature
            self.post({**asked, "signature": sign_body(asked, b"wrong-key", "k")}),
            self.post({**asked, "signature": {"alg": "none", "value": ""}}),
        ]
        self.assertEqual(len({json.dumps(r, sort_keys=True) for r in replies}), 1, replies)
        self.assertEqual(replies[0][0], 401)

    def test_a_signature_cannot_be_moved_to_a_different_request(self) -> None:
        asked = {"store_id": self.origin.store_id, "since_sequence": 99}
        signed = sign_body(asked, self.key, "k")
        status, _ = self.post({"store_id": self.origin.store_id, "since_sequence": -1,
                               "signature": signed})
        self.assertEqual(status, 401)

    def test_a_refused_request_changes_nothing(self) -> None:
        self.post({"store_id": self.origin.store_id, "since_sequence": -1})
        self.assertEqual(self.alice.log.head_seq, self.head)

    def test_control_a_correctly_signed_request_gets_the_retractions(self) -> None:
        client = HttpTransport(self.origin_registry, self.origin.store_id)
        found = client.fetch_retractions(self.alice.store_id, since_sequence=-1)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].origin_store_id, self.alice.store_id)

    def test_the_client_with_the_wrong_key_is_refused(self) -> None:
        wrong = PeerRegistry({self.alice.store_id: Peer(self.alice.store_id,
                                                         self.served.endpoint, b"not-the-key")})
        with self.assertRaises(TransportError) as caught:
            HttpTransport(wrong, self.origin.store_id).fetch_retractions(self.alice.store_id)
        self.assertTrue(caught.exception.permanent)
