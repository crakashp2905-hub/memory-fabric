"""The Control Center's health-scan view: filters, drill-down, allowlisted output, read-only."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from memorygovfabric import MemoryFabric
from memorygovfabric.observability import scan_view
from memorygovfabric.scanner import open_adapter, scan, triage
from memorygovfabric.scanner.fixtures import MAPPING, NOW_MS, write

ROOT = Path(__file__).resolve().parents[1]


class ScanView(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        paths = write(self.dir / "fx")
        adapter = open_adapter("jsonl", paths["jsonl"], mapping=MAPPING)
        try:
            self.report = scan(adapter, now_ms=NOW_MS).to_json()
        finally:
            adapter.close()
        self.report_path = self.dir / "scan.json"
        self.report_path.write_text(json.dumps(self.report), encoding="utf-8")
        self.triage_path = self.dir / "triage.json"
        state = triage.apply({"schema": triage.TRIAGE_SCHEMA, "findings": {}}, self.report,
                             now_ms=1)
        self.target = next(f for f in self.report["findings"] if f["rule"] == "MF-LIFE-001")
        triage.set_status(state, self.target["id"], "acknowledged", by="reviewer", now_ms=2,
                          note="looking into it")
        triage.save(str(self.triage_path), state)

    def test_filters_and_facets_cover_every_finding(self) -> None:
        view = scan_view.summary(self.report_path, self.triage_path)
        self.assertEqual(view["total"], len(self.report["findings"]))
        self.assertEqual(sum(view["facets"]["severity"].values()), view["total"])
        high = scan_view.summary(self.report_path, self.triage_path, severity="high", limit=500)
        self.assertEqual(high["total"], view["facets"]["severity"]["high"])
        self.assertTrue(all(f["severity"] == "high" for f in high["findings"]))
        acked = scan_view.summary(self.report_path, self.triage_path, status="acknowledged")
        self.assertEqual([f["id"] for f in acked["findings"]], [self.target["id"]])
        page = scan_view.summary(self.report_path, self.triage_path, offset=5, limit=3)
        self.assertEqual([f["id"] for f in page["findings"]],
                         [f["id"] for f in view["findings"][5:8]])

    def test_drill_down_shows_evidence_related_findings_and_history(self) -> None:
        detail = scan_view.finding(self.report_path, self.target["id"], self.triage_path)
        self.assertEqual(detail["finding"]["triage"]["status"], "acknowledged")
        self.assertEqual([h["event"] for h in detail["history"]], ["found", "status"])
        self.assertEqual(detail["history"][1]["to"], "acknowledged")
        uri = self.target["evidence"][0]["record"]["uri"]
        self.assertEqual(detail["record"], uri)
        for related in detail["related"]:
            self.assertEqual(related["evidence"][0]["record"]["uri"], uri)
        self.assertTrue(all("scan-triage" in a for a in detail["actions"]))
        with self.assertRaises(KeyError):
            scan_view.finding(self.report_path, "F-missing")

    def test_fields_outside_the_allowlist_never_reach_the_page(self) -> None:
        doctored = json.loads(self.report_path.read_text(encoding="utf-8"))
        doctored["findings"][0]["content"] = "the secret memory text"
        doctored["findings"][0]["evidence"][0]["text"] = "the secret memory text"
        doctored["source"]["password"] = "hunter2"
        path = self.dir / "doctored.json"
        path.write_text(json.dumps(doctored), encoding="utf-8")
        served = json.dumps([scan_view.summary(path, limit=500),
                             scan_view.finding(path, doctored["findings"][0]["id"])])
        self.assertNotIn("the secret memory text", served)
        self.assertNotIn("hunter2", served)

    def test_a_spilled_report_says_its_list_is_partial(self) -> None:
        doctored = dict(self.report)
        doctored["completeness"] = {**self.report["completeness"],
                                    "findings_total": len(self.report["findings"]) + 50}
        path = self.dir / "spilled.json"
        path.write_text(json.dumps(doctored), encoding="utf-8")
        view = scan_view.summary(path)
        self.assertTrue(view["truncated"])
        self.assertIn("most severe", view["caveat"])

    def test_unreadable_reports_are_errors_not_crashes(self) -> None:
        bad = self.dir / "bad.json"
        bad.write_text("[]", encoding="utf-8")
        for path in (bad, self.dir / "absent.json"):
            with self.assertRaises(scan_view.ScanViewError):
                scan_view.summary(path)

    def test_the_control_center_route_and_tab(self) -> None:
        from memorygovfabric.observability.server import Api, ApiError

        saved = {k: os.environ.pop(k, None) for k in ("MEMORY_FABRIC_SCAN_REPORT",
                                                      "MEMORY_FABRIC_SCAN_TRIAGE")}
        db = str(self.dir / "store.db")
        fabric = MemoryFabric(db)
        try:
            api = Api(fabric)
            self.assertFalse(api.handle("/api/scan", {})["configured"])
            os.environ["MEMORY_FABRIC_SCAN_REPORT"] = str(self.report_path)
            os.environ["MEMORY_FABRIC_SCAN_TRIAGE"] = str(self.triage_path)
            view: dict[str, Any] = api.handle("/api/scan", {"rule": ["MF-LIFE-001"]})
            detail = api.handle(f"/api/scan/{self.target['id']}", {})
            with self.assertRaises(ApiError):
                api.handle("/api/scan/F-missing", {})
        finally:
            fabric.close()
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
        self.assertTrue(view["configured"])
        self.assertTrue(all(f["rule"] == "MF-LIFE-001" for f in view["findings"]))
        self.assertEqual(detail["finding"]["id"], self.target["id"])
        html = (ROOT / "src/memorygovfabric/observability/static/dashboard.html").read_text(
            encoding="utf-8")
        self.assertIn('data-tab="scan"', html)
        self.assertIn('id="tab-scan"', html)
        self.assertIn("scan: loadScan", html)


if __name__ == "__main__":
    unittest.main()
