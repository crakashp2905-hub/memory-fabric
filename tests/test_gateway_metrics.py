"""Gateway metrics: queue depth, provider health, coverage and request latency (CP14-07)."""

from __future__ import annotations

import unittest

from memorygovfabric.gateway.serving import RequestStats, render_gateway_metrics

from tests.test_gateway_serving import Http


class GatewayMetrics(Http):
    def test_metrics_report_requests_latency_health_and_queue(self) -> None:
        text = "refund limit is 500 for account 4417"
        self.call("write", {"content": text, "idempotency_key": "k1"}, self.bot)
        self.call("search", {"query": "refund"}, self.bot)
        self.call("search", {"query": "refund"})  # unauthenticated: counted as 401
        status, m, text = self.call("metrics", cred=self.bot, method="GET")
        self.assertEqual(status, 200)
        self.assertTrue(m["provider_healthy"])
        counts = {(r["op"], r["status"]): r["count"] for r in m["requests"]}
        self.assertEqual(counts[("write", 200)], 1)
        self.assertEqual(counts[("search", 200)], 1)
        self.assertEqual(counts[("search", 401)], 1)
        self.assertGreaterEqual(m["latency_seconds_sum"]["search"], 0)  # coarse clocks (Windows) can read 0
        self.assertIn("outbox_depth", m)
        self.assertGreaterEqual(m["instrumented_agents"], 1)
        # No content, memory id or credential appears in the export.
        self.assertNotIn("4417", text)
        self.assertNotIn("mem_", text)

    def test_metrics_require_a_credential(self) -> None:
        status, _, _ = self.call("metrics", method="GET")
        self.assertEqual(status, 401)

    def test_unknown_operations_cannot_grow_the_label_set(self) -> None:
        stats = RequestStats()
        for i in range(50):
            stats.record(f"made_up_{i}", 404, 0.001)
        self.assertEqual({r["op"] for r in stats.snapshot()["requests"]}, {"unknown"})

    def test_provider_down_is_visible_and_text_renders(self) -> None:
        def broken() -> dict:
            from memorygovfabric.gateway.contract import ProviderError
            raise ProviderError("unavailable", "down", applied=False)
        self.gateway.provider.health = broken  # type: ignore[method-assign]
        self.call("search", {"query": "x"}, self.bot)
        _, m, _ = self.call("metrics", cred=self.bot, method="GET")
        self.assertFalse(m["provider_healthy"])
        text = render_gateway_metrics(m)
        self.assertIn("mf_gateway_provider_healthy 0", text)
        self.assertIn("mf_gateway_requests_total{", text)


if __name__ == "__main__":
    unittest.main()
