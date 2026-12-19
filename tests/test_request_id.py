"""Every HTTP surface echoes a request ID, and never an unsafe caller-supplied one (CP13-05)."""

from __future__ import annotations

import threading
import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.request_id import HEADER, new_request_id, request_id_from


class Helper(unittest.TestCase):
    def test_a_plain_caller_value_is_kept(self) -> None:
        self.assertEqual(request_id_from("abc-123_x.y:z"), "abc-123_x.y:z")

    def test_unsafe_or_long_values_are_replaced(self) -> None:
        for bad in ("", "a b", "x" * 65, "a\r\nX-Injected: 1", "é", None):
            got = request_id_from(bad)
            self.assertRegex(got, r"^req_[0-9a-f]{20}$", repr(bad))

    def test_minted_ids_are_distinct(self) -> None:
        self.assertEqual(len({new_request_id() for _ in range(200)}), 200)


def _get(port: int, path: str, method: str = "GET", supplied: str | None = None) -> tuple[int, str | None]:
    import urllib.error
    import urllib.request

    headers = {HEADER: supplied} if supplied else {}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=b"{}" if method == "POST" else None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, res.headers.get(HEADER)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get(HEADER)


class Dashboard(unittest.TestCase):
    def test_ids_are_echoed_on_success_and_on_errors(self) -> None:
        from memorygovfabric.observability.server import build_server

        fabric = MemoryFabric(":memory:")
        self.addCleanup(fabric.close)
        server = build_server(fabric, "127.0.0.1", 0, True, None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        for path, method in (("/api/overview", "GET"), ("/api/nope", "GET"),
                             ("/api/memories", "POST")):
            status, got = _get(port, path, method, "client-7")
            self.assertEqual(got, "client-7", f"{method} {path} {status}")
        self.assertRegex(_get(port, "/api/overview")[1] or "", r"^req_[0-9a-f]{20}$")
        self.assertRegex(_get(port, "/api/overview", supplied="bad value!")[1] or "", r"^req_")


class AgentApi(unittest.TestCase):
    def test_ids_are_echoed_on_success_and_on_refusals(self) -> None:
        from tests.test_agent_api import ApiCase

        case = ApiCase("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        for path, method in (("/v1/recall", "POST"), ("/v1/nope", "POST"), ("/v1/recall", "GET")):
            status, got = _get(case.port, path, method, "client-9")
            self.assertEqual(got, "client-9", f"{method} {path} {status}")
        self.assertRegex(_get(case.port, "/v1/recall", "POST")[1] or "", r"^req_")


class Gateway(unittest.TestCase):
    def test_ids_are_echoed(self) -> None:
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
        for path, method in (("/v1/gateway/search", "POST"), ("/v1/gateway/nope", "POST")):
            status, got = _get(port, path, method, "client-3")
            self.assertEqual(got, "client-3", f"{method} {path} {status}")
        self.assertRegex(_get(port, "/v1/gateway/search", "POST")[1] or "", r"^req_")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
