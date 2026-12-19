"""Hostile request shape: nesting that used to crash a handler is a 400, and the server lives on.

`json.loads` raises RecursionError (not a ValueError) on a few thousand open
brackets, which the handlers did not catch: the connection dropped with no
answer. Bodies were already size-capped; these tests cap what shape they may take.
"""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request

from memorygovfabric.limits import MAX_JSON_DEPTH, loads_bounded

DEEP = b"[" * 20000 + b"]" * 20000
JUST_OVER = (b"[" * (MAX_JSON_DEPTH + 1)) + (b"]" * (MAX_JSON_DEPTH + 1))


def _post(port: int, path: str, raw: bytes) -> int:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=raw, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status
    except urllib.error.HTTPError as exc:
        return exc.code


class Helper(unittest.TestCase):
    def test_ordinary_bodies_pass(self) -> None:
        self.assertEqual(loads_bounded(b'{"a": [1, {"b": 2}]}'), {"a": [1, {"b": 2}]})

    def test_stdlib_recursion_becomes_a_value_error(self) -> None:
        with self.assertRaises(ValueError):
            loads_bounded(DEEP)

    def test_the_depth_limit_is_exact(self) -> None:
        loads_bounded(b"[" * MAX_JSON_DEPTH + b"]" * MAX_JSON_DEPTH)
        with self.assertRaises(ValueError):
            loads_bounded(JUST_OVER)

    def test_bad_json_is_still_a_value_error(self) -> None:
        with self.assertRaises(ValueError):
            loads_bounded(b"{nope")


class AgentApi(unittest.TestCase):
    def test_deep_nesting_is_a_400_and_the_server_keeps_serving(self) -> None:
        from tests.test_agent_api import ApiCase

        case = ApiCase("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        for raw in (DEEP[:30000], JUST_OVER):
            self.assertEqual(_post(case.port, "/v1/recall", raw), 400)
        status, _body = case.post("recall", {"query": "pilot cable"}, case.token())
        self.assertEqual(status, 200)


class Gateway(unittest.TestCase):
    def test_deep_nesting_is_a_400(self) -> None:
        from tests.test_gateway_serving import _fabric
        from memorygovfabric.gateway import LocalSQLiteProvider, MemoryGateway
        from memorygovfabric.gateway.serving import GatewayApi, build_gateway_server

        fabric, _bot, _ops = _fabric()
        self.addCleanup(fabric.close)
        server = build_gateway_server(GatewayApi(MemoryGateway(fabric, LocalSQLiteProvider())),
                                      "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        self.assertEqual(_post(port, "/v1/gateway/search", DEEP[:30000]), 400)
        self.assertEqual(_post(port, "/v1/gateway/search", json.dumps({}).encode()), 401)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
