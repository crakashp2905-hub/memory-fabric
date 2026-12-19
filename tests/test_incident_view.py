"""Control Center views for blast radius (§4.9) and incidents (§5.12): read-only, no content."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from memorygovfabric.observability import incident_view
from tests.test_incidents import _Store

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ("Refunds over 500", "Refund 812", "Refund 901", "Refund 640")


class BlastView(_Store):
    def test_graph_tiers_and_queue(self) -> None:
        view = incident_view.blast_view(self.fabric, self.policy)
        ids = {n["id"] for n in view["graph"]["nodes"]}
        self.assertTrue({self.policy, self.derived_a, self.derived_b} <= ids)
        self.assertNotIn(self.independent, view["impact"]["affected"]["records"])
        self.assertEqual(view["graph"]["nodes"][0]["depth"], 0)
        # The queue puts what a person must look at first: decisions and executed actions,
        # then records; unknowns come last and are never absent.
        priorities = [q["priority"] for q in view["queue"]]
        self.assertEqual(priorities, sorted(priorities))
        kinds = [q["kind"] for q in view["queue"]]
        self.assertIn("decision", kinds)
        self.assertIn("record", kinds)
        self.assertEqual(kinds[-1], "unknown")
        self.assertTrue(all(q["action"].startswith("memorygovfabric") for q in view["queue"]
                            if q["action"]))

    def test_filters_follow_only_the_asked_confidence(self) -> None:
        proven = incident_view.blast_view(self.fabric, self.policy, confidence=["proven"])
        self.assertTrue(proven["graph"]["edges"])
        self.assertEqual({e["confidence"] for e in proven["graph"]["edges"]}, {"proven"})
        observed = incident_view.blast_view(self.fabric, self.policy, confidence=["observed"])
        self.assertEqual({e["confidence"] for e in observed["graph"]["edges"]}, {"observed"})
        self.assertNotIn(self.derived_a, {n["id"] for n in observed["graph"]["nodes"]})
        with self.assertRaises(ValueError):
            incident_view.blast_view(self.fabric, self.policy, confidence=["certain"])
        with self.assertRaises(ValueError):
            incident_view.blast_view(self.fabric, self.policy, kinds=["telepathy"])

    def test_export_is_redacted_and_the_views_hold_no_content(self) -> None:
        export = incident_view.blast_export(self.fabric, self.policy)
        self.assertTrue(export["redacted"])
        dump = json.dumps([export, incident_view.blast_view(self.fabric, self.policy)])
        for text in TEXTS:
            self.assertNotIn(text, dump)

    def test_the_views_are_read_only(self) -> None:
        before = [e.seq for e in self.fabric.log.read()]
        incident_view.blast_view(self.fabric, self.policy)
        incident_view.blast_export(self.fabric, self.policy)
        incident_view.incidents_view(self.fabric)
        self.assertEqual([e.seq for e in self.fabric.log.read()], before)


class IncidentViews(_Store):
    def test_timeline_notes_queue_and_export(self) -> None:
        iid = self.open_and_investigate()
        self.ledger.note(iid, "checked with finance", actor="analyst")
        overview = incident_view.incidents_view(self.fabric)
        self.assertEqual(overview["open"], 1)
        [waiting] = overview["approval_queue"]
        self.assertEqual(waiting["incident_id"], iid)
        self.assertIn("incidents contain", waiting["action"])
        detail = incident_view.incident_detail(self.fabric, iid)
        changes = [t["change"] for t in detail["timeline"]]
        self.assertEqual(changes[0], "opened")
        self.assertIn("note", changes)
        self.assertEqual([t["ts"] for t in detail["timeline"]],
                         sorted(t["ts"] for t in detail["timeline"]))
        self.assertIn("time_to_contain_ms", detail["metrics"])
        export = incident_view.incident_export(self.fabric, iid)
        dump = json.dumps([overview, detail, export])
        for text in TEXTS:
            self.assertNotIn(text, dump)

    def test_containment_across_authors_waits_for_a_second_principal(self) -> None:
        inc = self.ledger.open(reporter="analyst", memory_ids=[self.policy, self.correct],
                               trigger={"kind": "operator"}, severity="critical")
        self.ledger.investigate(inc.incident_id, actor="analyst")
        [waiting] = incident_view.incidents_view(self.fabric)["approval_queue"]
        self.assertIn("second principal", waiting["needs"])
        self.assertIn("--approved-by", waiting["action"])

    def test_malformed_or_missing_incidents(self) -> None:
        with self.assertRaises(ValueError):
            incident_view.incident_detail(self.fabric, "../../etc")
        with self.assertRaises(KeyError):
            incident_view.incident_detail(self.fabric, "inc_" + "0" * 20)

    def test_the_control_center_routes_and_tabs(self) -> None:
        from memorygovfabric.observability.server import Api, ApiError

        iid = self.open_and_investigate()
        api = Api(self.fabric)
        self.assertEqual(api.handle(f"/api/blast/{self.policy}", {"confidence": ["proven"]})
                         ["memory_id"], self.policy)
        self.assertTrue(api.handle(f"/api/blast/{self.policy}/export", {})["redacted"])
        self.assertEqual(api.handle("/api/incidents", {})["open"], 1)
        self.assertEqual(api.handle(f"/api/incidents/{iid}", {})["incident"]["incident_id"], iid)
        self.assertEqual(api.handle(f"/api/incidents/{iid}/export", {})["incident"]
                         ["incident_id"], iid)
        for bad in ("/api/blast/not-a-ulid", "/api/incidents/inc_" + "0" * 20,
                    "/api/blast/" + "0" * 26):
            with self.assertRaises(ApiError):
                api.handle(bad, {})
        html = (ROOT / "src/memorygovfabric/observability/static/dashboard.html").read_text(
            encoding="utf-8")
        for tab in ("blast", "incidents"):
            self.assertIn(f'data-tab="{tab}"', html)
            self.assertIn(f'id="tab-{tab}"', html)


if __name__ == "__main__":
    unittest.main()
