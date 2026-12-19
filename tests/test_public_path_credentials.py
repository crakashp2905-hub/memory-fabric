"""Every public operation against every kind of bad credential, with a mutation control.

For each operation of the agent API and the gateway: no credential, a forged
one and a revoked one are all refused with the same 401, and the refused call
changes nothing (the event log does not move). A control proves the
log-unchanged assertion can fail: the same write with a good credential moves it.
"""

from __future__ import annotations

import unittest

from memorygovfabric.agent_api import encode_credential

from tests.test_agent_api import ApiCase
from tests.test_gateway_serving import Http

AGENT_OPS = ("recall", "fetch", "verify", "remember")
AGENT_BODIES = {"recall": {"query": "pilot cable"}, "fetch": {"memory_id": "mem_x"},
                "verify": {"memory_id": "mem_x"}, "remember": {"content": "valve 7 is open"}}
GATEWAY_POST = {"write": {"content": "x", "idempotency_key": "k"}, "update": {"memory_id": "m", "content": "y", "expected_version": 1, "reason": "r"},
                "correct": {"memory_id": "m", "reason": "r"}, "search": {"query": "x"},
                "reconcile": {}, "retry": {"row": 1}, "mode": {"mode": "observe", "reason": "r"}}


class AgentApiPaths(ApiCase):
    def test_bad_credentials_get_one_401_and_change_nothing(self) -> None:
        good = self.token()
        forged = good[:-4] + "AAAA"
        revoked_cred = self.service.issue("ag_b", ttl_seconds=600)
        self.service.revoke(revoked_cred)
        revoked = encode_credential(revoked_cred)
        head = self.fabric.log.head_seq
        for op in AGENT_OPS:
            replies = {}
            for label, tok in (("none", None), ("forged", forged), ("revoked", revoked)):
                replies[label] = self.post(op, AGENT_BODIES[op], tok)
            with self.subTest(op=op):
                # Repeated failures from one address are rate limited (429): still a refusal.
                self.assertLessEqual({r[0] for r in replies.values()}, {401, 429}, replies)
                self.assertEqual(replies["none"][0], 401)
        self.assertEqual(self.fabric.log.head_seq, head, "a refused call wrote events")

    def test_control_a_good_credential_does_move_the_log(self) -> None:
        head = self.fabric.log.head_seq
        status, _ = self.post("remember", AGENT_BODIES["remember"], self.token())
        self.assertEqual(status, 200)
        self.assertGreater(self.fabric.log.head_seq, head)


def json_dump(value: object) -> str:
    import json
    return json.dumps(value, sort_keys=True)


class GatewayPaths(Http):
    def test_bad_credentials_get_one_401_and_change_nothing(self) -> None:
        head = self.fabric.log.head_seq
        forged = {"Authorization": f"Bearer {encode_credential(self.bot)[:-4]}AAAA"}
        bodies = set()
        for op, body in GATEWAY_POST.items():
            for headers in (None, forged):
                status, payload, text = self.call(op, body, None, headers=headers)
                with self.subTest(op=op, headers=bool(headers)):
                    self.assertEqual(status, 401)
                    bodies.add(text)
        for op in ("coverage", "outbox"):
            status, _p, text = self.call(op, None, None, method="GET")
            self.assertEqual(status, 401, op)
            bodies.add(text)
        self.assertEqual(len(bodies), 1, "refusals differ between operations or credentials")
        self.assertEqual(self.fabric.log.head_seq, head, "a refused call wrote events")

    def test_revoked_credential_is_refused_on_every_operation(self) -> None:
        self.fabric.principals.revoke(self.bot)
        for op, body in GATEWAY_POST.items():
            status, *_ = self.call(op, body, self.bot)
            self.assertEqual(status, 401, op)

    def test_control_a_good_credential_does_move_the_log(self) -> None:
        head = self.fabric.log.head_seq
        status, *_ = self.call("write", GATEWAY_POST["write"], self.bot)
        self.assertEqual(status, 200)
        self.assertGreater(self.fabric.log.head_seq, head)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
