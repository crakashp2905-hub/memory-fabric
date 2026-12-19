"""Boundary contracts (CP01-07): versioned, validated where they enter, refused across versions."""

from __future__ import annotations

import json
import unittest

from memorygovfabric.gateway.contract import (CONTRACT_VERSION, CoverageReport, DecisionRef,
                                            EvidenceRef, MemoryRef, SourceRef, parse_contract)


class RoundTrip(unittest.TestCase):
    def test_every_contract_round_trips_through_json(self) -> None:
        ref = MemoryRef("acme", "qdrant-1", "acme-mem", "01ABC", 2)
        objects = [
            ref,
            SourceRef("transcript", "task-7.ep-3", "acme", 1_700_000_000_000),
            EvidenceRef("01ABC", 2, "acme", ref),
            EvidenceRef("01ABC", 1, "acme"),
            DecisionRef("gate:12", "gate", "acme", 12),
            CoverageReport("provider copies", ("ns-a",), ("direct provider writes",), ()),
        ]
        for obj in objects:
            with self.subTest(obj=type(obj).__name__):
                wire = json.loads(json.dumps(obj.to_json()))
                self.assertEqual(wire["contract"], CONTRACT_VERSION)
                self.assertEqual(parse_contract(wire), obj)


class Refusals(unittest.TestCase):
    def test_malformed_objects_fail_where_they_are_built(self) -> None:
        bad = [
            lambda: SourceRef("rumour", "x", "acme"),
            lambda: SourceRef("agent", "has space", "acme"),
            lambda: EvidenceRef("01ABC", 0, "acme"),
            lambda: EvidenceRef("01ABC", True, "acme"),  # type: ignore[arg-type]
            lambda: EvidenceRef("01ABC", 1, "acme", MemoryRef("other", "p", "n", "01ABC")),
            lambda: DecisionRef("d1", "vibe", "acme"),
            lambda: DecisionRef("d1", "action", "acme", 0),
            lambda: CoverageReport("", (), (), ()),
            lambda: CoverageReport("s", "not-a-tuple", (), ()),  # type: ignore[arg-type]
        ]
        for build in bad:
            with self.subTest(build=build), self.assertRaises(ValueError):
                build()

    def test_another_contract_version_is_refused_not_guessed(self) -> None:
        wire = SourceRef("agent", "a1", "acme").to_json()
        wire["contract"] = "2"
        with self.assertRaises(ValueError):
            parse_contract(wire)

    def test_unknown_types_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            parse_contract({"contract": CONTRACT_VERSION, "type": "Anything"})
        with self.assertRaises(ValueError):
            parse_contract(["not", "an", "object"])  # type: ignore[arg-type]


class Coverage(unittest.TestCase):
    def test_complete_only_without_gaps(self) -> None:
        self.assertTrue(CoverageReport("s", ("a",), (), ()).complete)
        self.assertFalse(CoverageReport("s", ("a",), ("direct writes",), ()).complete)
        self.assertFalse(CoverageReport("s", ("a",), (), ("ns never reconciled",)).complete)

    def test_a_report_cannot_claim_completeness_while_naming_a_gap(self) -> None:
        wire = CoverageReport("s", (), ("direct writes",), ()).to_json()
        wire["complete"] = True
        with self.assertRaises(ValueError):
            parse_contract(wire)


if __name__ == "__main__":
    unittest.main()
