"""NMO checklist 8.4 (NMO-192): structured logs and metrics -- the two sub-parts of this
software-quality item not yet covered by existing deterministic-fixture/migration tests."""

from __future__ import annotations

import unittest

from memory_fabric_neural.runtime.telemetry import LogRecord, Metrics, StructuredLogger


class StructuredLogging(unittest.TestCase):
    def test_log_records_level_event_and_fields(self) -> None:
        logger = StructuredLogger()
        record = logger.log("info", "forward_pass", tokens=3, hook_points=2)
        self.assertEqual(record.level, "info")
        self.assertEqual(record.event, "forward_pass")
        self.assertEqual(dict(record.fields), {"tokens": 3, "hook_points": 2})

    def test_an_unknown_level_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            LogRecord("verbose", "x", (), 0.0)

    def test_a_non_json_serializable_field_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            LogRecord("info", "x", (("obj", object()),), 0.0)

    def test_filter_narrows_by_level_and_event(self) -> None:
        logger = StructuredLogger()
        logger.log("info", "a")
        logger.log("error", "b")
        logger.log("info", "b")
        self.assertEqual(len(logger.filter(level="info")), 2)
        self.assertEqual(len(logger.filter(event="b")), 2)
        self.assertEqual(len(logger.filter(level="error", event="b")), 1)

    def test_as_dict_merges_fields_with_the_envelope(self) -> None:
        logger = StructuredLogger()
        record = logger.log("debug", "x", a=1)
        d = record.as_dict()
        self.assertEqual(d["level"], "debug")
        self.assertEqual(d["event"], "x")
        self.assertEqual(d["a"], 1)


class MetricsCollector(unittest.TestCase):
    def test_increment_accumulates(self) -> None:
        metrics = Metrics()
        metrics.increment("forward_passes")
        metrics.increment("forward_passes", by=4)
        self.assertEqual(metrics.counters()["forward_passes"], 5)

    def test_increment_rejects_a_negative_delta(self) -> None:
        metrics = Metrics()
        with self.assertRaises(ValueError):
            metrics.increment("x", by=-1)

    def test_gauge_is_overwritten_not_accumulated(self) -> None:
        metrics = Metrics()
        metrics.set_gauge("queue_depth", 3.0)
        metrics.set_gauge("queue_depth", 7.0)
        self.assertEqual(metrics.gauges()["queue_depth"], 7.0)

    def test_counters_and_gauges_are_independent_namespaces(self) -> None:
        metrics = Metrics()
        metrics.increment("x")
        metrics.set_gauge("x", 9.0)
        self.assertEqual(metrics.counters()["x"], 1)
        self.assertEqual(metrics.gauges()["x"], 9.0)


if __name__ == "__main__":
    unittest.main()
