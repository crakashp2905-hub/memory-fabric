"""Identity and authority cannot be laundered (CP02-04).

Through a recognised copy, a summary, a paraphrase with no recorded parent,
or an import from a provider, a transcript or a document, untrusted content
stays untrusted. Equivalence the store does not recognise is reported as
unknown, never counted as independent corroboration.
"""

from __future__ import annotations

import unittest
from unittest import mock

from memorygovfabric import MemoryFabric
from memorygovfabric import authority
from memorygovfabric.actions import AUTHORITY_INSUFFICIENT, ActionGate, ActionPolicy, ToolRule
from memorygovfabric.adapters.transcripts import ingest_transcript
from memorygovfabric.certificates import INDEPENDENCE_UNKNOWN, INSUFFICIENT_INDEPENDENT_SUPPORT
from memorygovfabric.governance.firewall import (Firewall, rule_capabilities_must_be_granted,
                                               rule_must_be_active, rule_restricted_stays_private)
from memorygovfabric.independence import (AUTHOR_EXPOSED, EXPOSURE_UNOBSERVED, SAME_ORIGIN,
                                        Corroboration, Independence)

TOOL_OUTPUT = "Valve V7 relief setting: 30 bar, per vendor note."
PARAPHRASE = "We should run V7's relief at 30 bar, as the vendor says."
REPORT = "Pump P4 at the north site is leaking oil from its seal."
REWORDED = "There is an oil leak at the north site: the seal on pump P4 has failed."
OWN = "North site walk-round: pump P4 seal weeping oil, about a cup an hour."


def store() -> MemoryFabric:
    return MemoryFabric(":memory:", auto_activate=True, firewall=Firewall(rules=(
        rule_restricted_stays_private, rule_must_be_active, rule_capabilities_must_be_granted)))


def gate(fabric: MemoryFabric, **rule: object) -> ActionGate:
    return ActionGate(fabric, ActionPolicy(
        tools={"act": ToolRule("act", **rule)},  # type: ignore[arg-type]
        grants={"ops": frozenset({"act"})}, approvers=frozenset({"lead"})))


def turns(text: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": text}, {"role": "assistant", "content": "Noted."}]


class AuthorityThroughAParaphrase(unittest.TestCase):
    def setUp(self) -> None:
        self.f = store()
        self.addCleanup(self.f.close)
        self.tool = self.f.remember("agent", TOOL_OUTPUT, context={"origin": "tool:vendor-feed"},
                                    scope="team")

    def test_an_author_shown_untrusted_content_cannot_reword_it_into_trust(self) -> None:
        shown = self.f.retrieve("ben", "V7 relief setting bar", k=3)
        self.assertIn(self.tool, [m.id for m in shown.exposed])
        reworded = self.f.remember("ben", PARAPHRASE, scope="team")
        a = self.f.authority(reworded)
        self.assertEqual(a.trust, authority.UNTRUSTED)
        self.assertIn(authority.EXPOSED_TO_UNTRUSTED, a.reasons)
        self.assertEqual(a.via[authority.EXPOSED_TO_UNTRUSTED], self.tool)
        self.assertFalse(a.hard)
        decision = gate(self.f).authorize("act", "ops", self.f.certify("act", [reworded], "ops"))
        self.assertEqual(decision.reason_code, AUTHORITY_INSUFFICIENT)

    def test_the_same_words_from_an_author_never_shown_it_keep_their_trust(self) -> None:
        own = self.f.remember("cara", PARAPHRASE, scope="team")
        self.assertEqual(self.f.authority(own).trust, authority.UNVERIFIED)

    def test_being_shown_it_afterwards_does_not_reach_back(self) -> None:
        own = self.f.remember("cara", PARAPHRASE, scope="team")
        self.f.retrieve("cara", "V7 relief setting bar", k=3)
        self.assertEqual(self.f.authority(own).trust, authority.UNVERIFIED)

    def test_it_is_transitive_through_a_second_paraphrase(self) -> None:
        self.f.retrieve("ben", "V7 relief setting bar", k=3)
        first = self.f.remember("ben", PARAPHRASE, scope="team")
        self.f.quarantine(self.tool, reason="test", actor="op")
        shown = self.f.retrieve("dev", "run V7 relief 30 bar vendor", k=3)
        self.assertIn(first, [m.id for m in shown.exposed])
        second = self.f.remember("dev", "V7 relief goes to 30 bar.", scope="team")
        self.assertEqual(self.f.authority(second).trust, authority.UNTRUSTED)

    def test_a_reviewer_other_than_the_author_can_lift_it(self) -> None:
        self.f.retrieve("ben", "V7 relief setting bar", k=3)
        reworded = self.f.remember("ben", PARAPHRASE, scope="team")
        with self.assertRaises(Exception):
            self.f.elevate(reworded, approver="ben", reason="self-certify")
        self.assertEqual(self.f.elevate(reworded, approver="lead", reason="checked").trust,
                         authority.ELEVATED)


class AuthorityThroughImports(unittest.TestCase):
    def setUp(self) -> None:
        self.f = store()
        self.addCleanup(self.f.close)

    def test_a_transcript_import_is_an_import(self) -> None:
        result = ingest_transcript(self.f, "ingest", "chat-1", turns(TOOL_OUTPUT))
        a = self.f.authority(result["memory_id"])
        self.assertIn(authority.IMPORTED, a.reasons)
        self.assertEqual(a.trust, authority.UNTRUSTED)

    def test_a_derived_summary_of_an_import_stays_untrusted(self) -> None:
        result = ingest_transcript(self.f, "ingest", "chat-1", turns(TOOL_OUTPUT))
        summary = self.f.derive("summariser", "V7 relief: 30 bar.", parents=[result["memory_id"]],
                                scope="team")
        self.assertEqual(self.f.authority(summary).trust, authority.UNTRUSTED)

    def test_a_recognised_copy_of_an_untrusted_note_stays_untrusted(self) -> None:
        tool = self.f.remember("agent", TOOL_OUTPUT, context={"origin": "tool:vendor-feed"},
                               scope="team")
        copy = self.f.remember("clerk", TOOL_OUTPUT, scope="team")
        self.assertEqual(self.f.state.copy_of.get(copy), tool)
        self.assertEqual(self.f.authority(copy).trust, authority.UNTRUSTED)


class Corroborations(unittest.TestCase):
    def setUp(self) -> None:
        self.f = store()
        self.addCleanup(self.f.close)
        self.a = self.f.remember("ana", REPORT, scope="team")

    def classify(self, *ids: str) -> Corroboration:
        return Independence(self.f).corroboration(list(ids))

    def gate_two(self, *ids: str) -> object:
        cert = self.f.certify("act", list(ids), "ops", min_independent_sources=2)
        return gate(self.f).authorize("act", "ops", cert)

    def test_two_observed_independent_reports_count_twice(self) -> None:
        b = self.f.remember("cara", OWN, scope="team")
        c = self.classify(self.a, b)
        self.assertEqual((c.count, c.unknown), (2, ()))
        self.assertTrue(self.gate_two(self.a, b).allowed)  # type: ignore[attr-defined]

    def test_a_paraphrase_by_an_exposed_author_is_unknown_not_a_second_source(self) -> None:
        self.f.retrieve("ben", "pump P4 north site leak", k=3)
        b = self.f.remember("ben", REWORDED, scope="team")
        c = self.classify(self.a, b)
        self.assertEqual(c.count, 1)
        self.assertEqual(c.unknown, ((b, AUTHOR_EXPOSED),))
        decision = self.gate_two(self.a, b)
        self.assertFalse(decision.allowed)  # type: ignore[attr-defined]
        self.assertIn(INSUFFICIENT_INDEPENDENT_SUPPORT, decision.reason_codes)  # type: ignore[attr-defined]
        self.assertIn(INDEPENDENCE_UNKNOWN, decision.reason_codes)  # type: ignore[attr-defined]

    def test_an_import_whose_exposures_were_never_recorded_is_unknown(self) -> None:
        result = ingest_transcript(self.f, "ingest", "chat-1", turns(OWN))
        c = self.classify(self.a, result["memory_id"])
        self.assertEqual(c.count, 1)
        self.assertEqual(c.unknown, ((result["memory_id"], EXPOSURE_UNOBSERVED),))

    def test_a_recognised_copy_is_dependent(self) -> None:
        copy = self.f.remember("clerk", REPORT, scope="team")
        c = self.classify(self.a, copy)
        self.assertEqual(c.count, 1)
        self.assertEqual(c.dependent, ((copy, SAME_ORIGIN),))

    def test_a_summary_of_two_real_reports_leaves_both_counted(self) -> None:
        b = self.f.remember("cara", OWN, scope="team")
        self.f.retrieve("dev", "pump P4 north site seal oil", k=5, group_by_source_root=False)
        summary = self.f.remember("dev", "P4 north: seal leaking (two reports).", scope="team")
        c = self.classify(self.a, b, summary)
        self.assertEqual(c.count, 2)
        self.assertEqual(c.unknown, ((summary, AUTHOR_EXPOSED),))

    def test_evidence_that_is_all_unknown_is_still_one_source(self) -> None:
        one = ingest_transcript(self.f, "ingest", "chat-1", turns(OWN))["memory_id"]
        two = ingest_transcript(self.f, "ingest", "chat-2", turns(REWORDED))["memory_id"]
        self.assertEqual(self.classify(one, two).count, 1)
        self.assertEqual(self.classify().count, 0)


class NegativeControls(unittest.TestCase):
    """The tests above fail when the defences are removed."""

    def test_counting_every_member_lets_the_paraphrase_through(self) -> None:
        f = store()
        self.addCleanup(f.close)
        a = f.remember("ana", REPORT, scope="team")
        f.retrieve("ben", "pump P4 north site leak", k=3)
        b = f.remember("ben", REWORDED, scope="team")
        everyone = Corroboration((a, b), (), ())
        with mock.patch.object(Independence, "corroboration", return_value=everyone):
            cert = f.certify("act", [a, b], "ops", min_independent_sources=2)
            self.assertTrue(gate(f).authorize("act", "ops", cert).allowed)

    def test_ignoring_exposure_launders_the_paraphrase_to_unverified(self) -> None:
        f = store()
        self.addCleanup(f.close)
        f.remember("agent", TOOL_OUTPUT, context={"origin": "tool:vendor-feed"}, scope="team")
        f.retrieve("ben", "V7 relief setting bar", k=3)
        reworded = f.remember("ben", PARAPHRASE, scope="team")
        with mock.patch.object(authority, "_exposed_untrusted", return_value=None):
            self.assertEqual(f.authority(reworded).trust, authority.UNVERIFIED)


if __name__ == "__main__":
    unittest.main()
