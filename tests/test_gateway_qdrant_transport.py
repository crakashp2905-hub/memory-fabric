"""Qdrant connector transport hardening, against a local stand-in HTTP server.

These run offline: the threats are in how the connector talks HTTP, not in
Qdrant itself (SECURITY.md, "Memory Security Gateway", GW2-GW5). The stand-in
answers like a Qdrant server would for the one call under test and records
what it received, so the test can see whether the API key went anywhere it
should not.
"""

from __future__ import annotations

import http.server
import json
import threading
import unittest
from typing import Any

from memorygovfabric.gateway import ProviderError
from memorygovfabric.gateway import qdrant as qdrant_module
from memorygovfabric.gateway.qdrant import QdrantProvider

FAKE_KEY = "-".join(("k", "test", "not", "a", "secret"))  # built at runtime: not a credential


class _Server:
    """A loopback HTTP server whose handler is a function of (path, headers)."""

    def __init__(self, respond: Any) -> None:
        self.seen: list[tuple[str, dict[str, str]]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server naming
                outer.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                status, headers, body = respond(self.path)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class Redirects(unittest.TestCase):
    def test_a_redirect_is_refused_and_the_key_is_not_replayed(self) -> None:
        target = _Server(lambda path: (200, {}, json.dumps({"version": "1.15.1"}).encode()))
        self.addCleanup(target.close)
        origin = _Server(lambda path: (302, {"Location": target.url + path}, b""))
        self.addCleanup(origin.close)
        provider = QdrantProvider(origin.url, api_key=FAKE_KEY)
        with self.assertRaises(ProviderError) as caught:
            provider.server_version()
        self.assertEqual(caught.exception.kind, "invalid")
        self.assertIn("redirect", caught.exception.detail)
        self.assertEqual(origin.seen[0][1].get("api-key"), FAKE_KEY)
        self.assertEqual(target.seen, [], "the redirect target must never be contacted")


class ResponseSize(unittest.TestCase):
    def test_an_oversized_response_is_refused(self) -> None:
        server = _Server(lambda path: (200, {}, b"x" * 2048))
        self.addCleanup(server.close)
        original = qdrant_module.MAX_RESPONSE_BYTES
        qdrant_module.MAX_RESPONSE_BYTES = 1024
        self.addCleanup(setattr, qdrant_module, "MAX_RESPONSE_BYTES", original)
        with self.assertRaises(ProviderError) as caught:
            QdrantProvider(server.url).server_version()
        self.assertIn("larger than 1024", caught.exception.detail)

    def test_a_response_at_the_limit_is_read(self) -> None:
        body = json.dumps({"version": "1.15.1"}).encode()
        server = _Server(lambda path: (200, {}, body))
        self.addCleanup(server.close)
        original = qdrant_module.MAX_RESPONSE_BYTES
        qdrant_module.MAX_RESPONSE_BYTES = len(body)
        self.addCleanup(setattr, qdrant_module, "MAX_RESPONSE_BYTES", original)
        self.assertEqual(QdrantProvider(server.url).server_version(), "1.15.1")


class UrlAndKey(unittest.TestCase):
    def test_credentials_in_the_url_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            QdrantProvider("https://user:pw@qdrant.example:6333")

    def test_a_query_or_fragment_is_refused(self) -> None:
        for url in ("https://qdrant.example/?api-key=x", "https://qdrant.example/#x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                QdrantProvider(url)

    def test_other_schemes_are_refused(self) -> None:
        for url in ("file:///etc/passwd", "ftp://qdrant.example", "qdrant.example:6333"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                QdrantProvider(url)

    def test_a_key_over_plain_http_is_refused_off_loopback(self) -> None:
        with self.assertRaises(ValueError):
            QdrantProvider("http://qdrant.example:6333", api_key="k")
        QdrantProvider("https://qdrant.example:6333", api_key="k")
        QdrantProvider("http://127.0.0.1:6333", api_key="k")
        QdrantProvider("http://localhost:6333", api_key="k")
        QdrantProvider("http://qdrant.example:6333")

    def test_the_key_never_appears_in_repr_or_the_instance_id(self) -> None:
        provider = QdrantProvider("https://qdrant.example:6333/base/", api_key=FAKE_KEY)
        self.assertNotIn(FAKE_KEY, repr(provider))
        self.assertNotIn(FAKE_KEY, provider._instance)
        self.assertEqual(provider._instance, "qdrant.example:6333_base")

    def test_the_instance_id_is_unchanged_for_a_plain_url(self) -> None:
        self.assertEqual(QdrantProvider("http://127.0.0.1:6333")._instance, "127.0.0.1:6333")


if __name__ == "__main__":
    unittest.main()
