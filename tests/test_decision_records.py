from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest

from memorygovfabric import (
    DecisionEdge, DecisionEdgeError, DecisionLedger, DecisionOption, DecisionRecord,
    DecisionAlternativeAssessment, DecisionImpact, DecisionTransitionError,
    DecisionReevaluationReceipt, Event, EventLog, EventType, EvidenceVersion,
)


class DecisionRecordSchemaTests(unittest.TestCase):
    def make_record(self) -> DecisionRecord:
        evidence = EvidenceVersion("memory-17", 3)
        return DecisionRecord(
            decision_id="decision-42",
            tenant_id="tenant-1",
            agent_id="agent-7",
            decided_at="2026-11-08T10:00:00Z",
            goal="Choose a safe deployment window",
            options=(
                DecisionOption("morning", "Deploy in the morning", (evidence,)),
                DecisionOption("defer", "Defer deployment", ()),
            ),
            chosen_option_id="morning",
            evidence_versions=(evidence,),
            constraints={"max_downtime_minutes": 15, "change_freeze": False},
        )

    def test_v1_round_trip_preserves_goal_options_evidence_and_constraints(self) -> None:
        original = self.make_record()
        payload = json.loads(json.dumps(original.to_dict()))
        restored = DecisionRecord.from_dict(payload)
        self.assertEqual(restored, original)
        self.assertEqual(restored.to_dict(), payload)
        self.assertEqual(restored.options[0].evidence, (EvidenceVersion("memory-17", 3),))

    def test_record_and_nested_constraints_are_immutable(self) -> None:
        constraints = {"region": "eu-west"}
        record = DecisionRecord("d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z",
                                "goal", (DecisionOption("a", "Option A"),),
                                "a", (), constraints)
        constraints["region"] = "us-east"
        self.assertEqual(record.constraints["region"], "eu-west")
        with self.assertRaises(TypeError):
            record.constraints["region"] = "us-east"  # type: ignore[index]

    def test_rejects_duplicate_or_unknown_option_selection(self) -> None:
        with self.assertRaisesRegex(ValueError, "unique"):
            DecisionRecord("d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z",
                           "goal", (DecisionOption("a", "A"),
                                    DecisionOption("a", "duplicate")), "a", (), {})
        with self.assertRaisesRegex(ValueError, "registered option"):
            DecisionRecord("d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z",
                           "goal", (DecisionOption("a", "A"),), "missing", (), {})

    def test_rejects_invalid_evidence_versions_status_and_schema(self) -> None:
        with self.assertRaisesRegex(ValueError, "positive integer"):
            EvidenceVersion("m1", 0)
        with self.assertRaisesRegex(ValueError, "status"):
            DecisionRecord("d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z",
                           "goal", (DecisionOption("a", "A"),), None,
                           (), {}, status="complete")
        payload = self.make_record().to_dict()
        payload["unregistered"] = True
        with self.assertRaisesRegex(ValueError, "fields"):
            DecisionRecord.from_dict(payload)
        for required in ("decision_id", "tenant_id", "agent_id", "decided_at"):
            incomplete = self.make_record().to_dict()
            del incomplete[required]
            with self.assertRaisesRegex(ValueError, "fields"):
                DecisionRecord.from_dict(incomplete)
        with self.assertRaisesRegex(ValueError, "timezone offset"):
            DecisionRecord("d2", "tenant-1", "agent-1", "2026-11-08T10:00:00",
                           "goal", (DecisionOption("a", "A"),), None, (), {})

    def test_status_vocabulary_requires_a_selected_option_after_proposal(self) -> None:
        base = self.make_record()
        for status in ("proposed", "approved", "executed", "superseded",
                       "requires_reconsideration"):
            if status == "proposed":
                record = base
            else:
                record = base.transition_status("approved", changed_at="2026-11-08T10:01:00Z",
                                                actor_id="reviewer")
                if status == "executed":
                    record = record.transition_status("executed", changed_at="2026-11-08T10:02:00Z",
                                                       actor_id="operator")
                elif status in {"superseded", "requires_reconsideration"}:
                    record = record.transition_status(status, changed_at="2026-11-08T10:02:00Z",
                                                      actor_id="reviewer")
            self.assertEqual(record.status, status)
        executed = (base.transition_status("approved", changed_at="2026-11-08T10:01:00Z",
                                           actor_id="reviewer")
                    .transition_status("executed", changed_at="2026-11-08T10:02:00Z",
                                       actor_id="operator"))
        self.assertEqual(DecisionRecord.from_dict(executed.to_dict()), executed)
        with self.assertRaises(DecisionTransitionError):
            base.transition_status("executed", changed_at="2026-11-08T10:01:00Z",
                                   actor_id="operator")
        approved = base.transition_status("approved", changed_at="2026-11-08T10:01:00Z",
                                          actor_id="reviewer")
        with self.assertRaises(DecisionTransitionError):
            approved.transition_status("proposed", changed_at="2026-11-08T10:02:00Z",
                                       actor_id="reviewer")
        self.assertEqual(base.status, "proposed")
        self.assertEqual(base.status_history, ())
        discontinuous = executed.to_dict()
        discontinuous["status_history"][1]["from_status"] = "proposed"
        discontinuous["status_history"][1]["to_status"] = "approved"
        with self.assertRaisesRegex(ValueError, "contiguous"):
            DecisionRecord.from_dict(discontinuous)

    def test_rejects_non_scalar_or_non_finite_constraints(self) -> None:
        with self.assertRaisesRegex(TypeError, "JSON scalar"):
            DecisionRecord("d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z",
                           "goal", (DecisionOption("a", "A"),), None,
                           (), {"nested": {"unsafe": True}})
        with self.assertRaisesRegex(ValueError, "finite"):
            DecisionRecord("d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z",
                           "goal", (DecisionOption("a", "A"),), None,
                           (), {"threshold": float("inf")})


class DecisionLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.log = EventLog()
        self.ledger = DecisionLedger(self.log, lambda: 1_800_000_000_000)
        self.evidence = EvidenceVersion("m1", 2)
        self.decision = DecisionRecord(
            "d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z", "choose",
            (DecisionOption("a", "A", (self.evidence,)),), "a", (self.evidence,), {},
        )

    def tearDown(self) -> None:
        self.log.close()

    def test_graph_keeps_seen_reliance_authorization_and_execution_distinct(self) -> None:
        self.ledger.record(self.decision)
        exposure = self.log.append(Event(
            EventType.EXPOSURE_DECIDED, 2,
            {"memory_id": "m1", "version": 2, "exposed": True, "propensity": 1.0},
            agent_id="agent-1",
        ))
        self.ledger.observe("d1", exposure.event_id, actor_id="agent-1",
                            recorded_at="2026-11-08T10:01:00Z")
        self.ledger.observe("d1", exposure.event_id, actor_id="agent-1",
                            recorded_at="2026-11-08T10:01:00Z")
        for relation, target in (("relied_on", "claim-1"),
                                 ("authorized", "effect:1"), ("executed", "effect:1")):
            self.ledger.link(DecisionEdge(f"edge-{relation}", "d1", relation, target,
                                          "agent-1", "2026-11-08T10:02:00Z",
                                          self.evidence if relation == "relied_on" else None))
        graph = self.ledger.graph("d1")
        self.assertEqual(len(graph.seen), 1)
        self.assertEqual(graph.seen[0].exposure_event_id, exposure.event_id)
        self.assertEqual(len(graph.relied_on), 1)
        self.assertEqual(graph.relied_on[0].target_id, "claim-1")
        self.assertEqual(len(graph.authorized), 1)
        self.assertEqual(len(graph.executed), 1)
        self.assertNotEqual(graph.authorized[0].edge_id, graph.executed[0].edge_id)
        with self.assertRaisesRegex(DecisionEdgeError, "edge_id already exists"):
            self.ledger.link(graph.relied_on[0])
        with self.assertRaisesRegex(DecisionEdgeError, "decision_id already exists"):
            self.ledger.record(self.decision)

    def test_ledger_replays_from_fresh_log_and_rejects_false_seen_or_unlinked_evidence(self) -> None:
        self.ledger.record(self.decision)
        replay = DecisionLedger(self.log, lambda: 1_800_000_000_000)
        self.assertEqual(replay.get("d1"), self.decision)
        with self.assertRaisesRegex(DecisionEdgeError, "listed by the decision"):
            replay.link(DecisionEdge("bad", "d1", "relied_on", "claim",
                                     "agent-1", "2026-11-08T10:02:00Z",
                                     EvidenceVersion("other", 1)))
        withheld = self.log.append(Event(
            EventType.EXPOSURE_DECIDED, 3,
            {"memory_id": "m1", "version": 2, "exposed": False, "propensity": 0.2},
        ))
        with self.assertRaisesRegex(DecisionEdgeError, "cannot be marked seen"):
            replay.observe("d1", withheld.event_id, actor_id="agent-1",
                           recorded_at="2026-11-08T10:03:00Z")
        wrong_actor = self.log.append(Event(
            EventType.EXPOSURE_DECIDED, 4,
            {"memory_id": "m1", "version": 2, "exposed": True, "propensity": 1.0},
            agent_id="another-agent",
        ))
        with self.assertRaisesRegex(DecisionEdgeError, "actor must match"):
            replay.observe("d1", wrong_actor.event_id, actor_id="agent-1",
                           recorded_at="2026-11-08T10:04:00Z")

    def test_typed_edges_require_evidence_only_for_reliance(self) -> None:
        with self.assertRaisesRegex(DecisionEdgeError, "exact evidence"):
            DecisionEdge("e1", "d1", "relied_on", "claim", "agent-1",
                         "2026-11-08T10:00:00Z")
        with self.assertRaisesRegex(DecisionEdgeError, "cannot carry"):
            DecisionEdge("e2", "d1", "executed", "effect:1", "agent-1",
                         "2026-11-08T10:00:00Z", self.evidence)

    def test_correction_impact_returns_exact_reliance_proof_and_its_effects(self) -> None:
        relying = self.decision
        sharing = DecisionRecord(
            "d2", "tenant-1", "agent-2", "2026-11-08T10:00:00Z", "other decision",
            (DecisionOption("a", "A", (self.evidence,)),), "a", (self.evidence,), {},
        )
        self.ledger.record(relying)
        self.ledger.record(sharing)
        proof = DecisionEdge("relied", "d1", "relied_on", "claim-1", "agent-1",
                             "2026-11-08T10:02:00Z", self.evidence)
        self.ledger.link(proof)
        for decision_id in ("d1", "d2"):
            self.ledger.link(DecisionEdge(f"auth-{decision_id}", decision_id, "authorized",
                                          f"receipt-{decision_id}", "reviewer",
                                          "2026-11-08T10:02:00Z"))
        correction = self.log.append(Event(
            EventType.MEMORY_VERSIONED, 5,
            {"memory": {"id": "m1", "version": 3}, "reason": "corrected"},
        ))
        impacts = self.ledger.impacts_from_event(correction.event_id)
        self.assertEqual(len(impacts), 1)
        self.assertEqual(impacts[0], DecisionImpact(
            correction.event_id, self.evidence, "d1", (proof,),
            (self.ledger.graph("d1").authorized[0],),
        ))
        self.assertEqual(self.ledger.impacts_for(self.evidence)[0].decision_id, "d1")
        self.assertEqual(self.ledger.impacts_for(self.evidence),
                         self.ledger.reference_impacts_for(self.evidence))
        scanned = self.ledger.index_stats["events_scanned"]
        self.log.append(Event(EventType.EPISODE_STARTED, 10))
        self.ledger.impacts_for(self.evidence)
        self.assertEqual(self.ledger.index_stats["events_scanned"] - scanned, 1)

    def test_reevaluation_receipt_is_exact_deterministic_and_advisory_after_replay(self) -> None:
        self.ledger.record(self.decision)
        proof = DecisionEdge("relied", "d1", "relied_on", "claim-1", "agent-1",
                             "2026-11-08T10:02:00Z", self.evidence)
        self.ledger.link(proof)
        effect = DecisionEdge("auth-1", "d1", "authorized", "receipt-1", "reviewer",
                              "2026-11-08T10:03:00Z")
        self.ledger.link(effect)
        correction = self.log.append(Event(
            EventType.MEMORY_VERSIONED, 5,
            {"memory": {"id": "m1", "version": 3}, "reason": "corrected"},
        ))
        before = len(self.log)
        receipt, = self.ledger.reevaluation_receipts_from_event(correction.event_id)
        self.assertEqual(len(self.log), before)
        self.assertEqual(receipt.changed_premise, self.evidence)
        self.assertEqual(receipt.current_decision_status, "proposed")
        self.assertEqual(receipt.proof_edge_ids, ("relied",))
        self.assertEqual(receipt.affected_effect_ids, ("auth-1",))
        self.assertTrue(receipt.reevaluation_required)
        self.assertFalse(receipt.action_authorized)
        self.assertEqual(json.loads(receipt.to_json()), receipt.to_dict())
        replay = DecisionLedger(self.log, lambda: 1_800_000_000_000)
        replayed, = replay.reevaluation_receipts_from_event(correction.event_id)
        self.assertEqual(replayed, receipt)
        self.assertEqual(replayed.to_json(), receipt.to_json())

    def test_reevaluation_receipt_rejects_authority_or_missing_exact_proof(self) -> None:
        with self.assertRaisesRegex(ValueError, "never grant action authority"):
            DecisionReevaluationReceipt(
                "r", "trigger", "d1", self.evidence, "proposed", ("proof",), (),
                action_authorized=True,
            )
        with self.assertRaisesRegex(ValueError, "at least one"):
            DecisionReevaluationReceipt(
                "r", "trigger", "d1", self.evidence, "proposed", (), (),
            )

    def test_retraction_impact_uses_its_exact_source_version(self) -> None:
        self.ledger.record(self.decision)
        proof = DecisionEdge("relied", "d1", "relied_on", "claim-1", "agent-1",
                             "2026-11-08T10:02:00Z", self.evidence)
        self.ledger.link(proof)
        retraction = self.log.append(Event(
            EventType.RETRACTION_APPLIED, 6,
            {"origin_memory_id": "origin-m1", "origin_memory_version": 7,
             "local_memory_id": "m1"},
        ))
        self.assertEqual(self.ledger.impacts_from_event(retraction.event_id)[0].proof_edges,
                         (proof,))

    def test_impact_query_rejects_unrelated_trigger_types(self) -> None:
        unrelated = self.log.append(Event(EventType.EPISODE_STARTED, 7))
        with self.assertRaisesRegex(DecisionEdgeError, "must be MemoryVersioned"):
            self.ledger.impacts_from_event(unrelated.event_id)

    def test_graph_replay_rejects_forged_seen_edge(self) -> None:
        self.ledger.record(self.decision)
        self.log.append(Event(EventType.DECISION_SEEN, 8, {
            "decision_id": "d1", "exposure_event_id": "missing", "memory_id": "m1",
            "version": 2, "recorded_at": "2026-11-08T10:03:00Z",
        }, agent_id="agent-1"))
        with self.assertRaisesRegex(DecisionEdgeError, "does not match an exposed source"):
            self.ledger.graph("d1")

    def test_graph_replay_rejects_reliance_outside_decision_evidence(self) -> None:
        self.ledger.record(self.decision)
        forged = DecisionEdge("forged", "d1", "relied_on", "claim-1", "agent-1",
                              "2026-11-08T10:02:00Z", EvidenceVersion("other", 9))
        self.log.append(Event(EventType.DECISION_EDGE_RECORDED, 9,
                              {"edge": forged.to_dict()}, agent_id="agent-1"))
        with self.assertRaisesRegex(DecisionEdgeError, "absent from its decision"):
            self.ledger.graph("d1")

    def test_alternatives_keep_loss_reasons_and_flag_only_affected_rejection_basis(self) -> None:
        preferred = EvidenceVersion("preferred-evidence", 1)
        risk = EvidenceVersion("risk-evidence", 4)
        supplier = EvidenceVersion("supplier-evidence", 2)
        decision = DecisionRecord(
            "alternatives", "tenant-1", "agent-1", "2026-11-08T10:00:00Z", "select plan",
            (DecisionOption("preferred", "Preferred plan", (preferred,)),
             DecisionOption("risk", "Higher-risk plan", (risk,)),
             DecisionOption("supplier", "Supplier-dependent plan", (supplier,)),
             DecisionOption("unassessed", "Unassessed plan", (preferred,))),
            "preferred", (preferred, risk, supplier), {},
        )
        self.ledger.record(decision)
        self.ledger.assess_alternative(DecisionAlternativeAssessment(
            "alternatives", "risk", "Risk exceeded the allowed downtime",
            (risk,), "reviewer", "2026-11-08T10:01:00Z"))
        self.ledger.assess_alternative(DecisionAlternativeAssessment(
            "alternatives", "supplier", "Required supplier was unavailable",
            (supplier,), "reviewer", "2026-11-08T10:01:00Z"))
        views = {view.option_id: view for view in
                 self.ledger.reassess_alternatives("alternatives", risk)}
        self.assertEqual(views["preferred"].reconsideration, "selected")
        self.assertEqual(views["risk"].reconsideration, "reconsider")
        self.assertTrue(views["risk"].might_become_viable)
        self.assertEqual(views["risk"].rejection_reason,
                         "Risk exceeded the allowed downtime")
        self.assertEqual(views["supplier"].reconsideration, "still_rejected")
        self.assertFalse(views["supplier"].might_become_viable)
        self.assertEqual(views["unassessed"].reconsideration, "unassessed")
        self.assertEqual(DecisionRecord.from_dict(decision.to_dict()).status, "proposed")
        replay = DecisionLedger(self.log, lambda: 1_800_000_000_000)
        self.assertEqual(replay.reassess_alternatives("alternatives", risk), tuple(views.values()))
        with self.assertRaisesRegex(DecisionEdgeError, "assessment already exists"):
            replay.assess_alternative(DecisionAlternativeAssessment(
                "alternatives", "risk", "duplicate", (risk,), "reviewer",
                "2026-11-08T10:02:00Z"))

    def test_alternative_assessment_requires_exact_declared_blocking_evidence(self) -> None:
        decision = DecisionRecord(
            "d1", "tenant-1", "agent-1", "2026-11-08T10:00:00Z", "choose",
            (DecisionOption("a", "A", (self.evidence,)),
             DecisionOption("b", "B", (self.evidence,))),
            "a", (self.evidence,), {},
        )
        self.ledger.record(decision)
        invalid = DecisionAlternativeAssessment(
            "d1", "b", "Lost because of evidence",
            (EvidenceVersion("not-listed", 1),), "reviewer", "2026-11-08T10:00:00Z")
        with self.assertRaisesRegex(DecisionEdgeError, "listed by the alternative"):
            self.ledger.assess_alternative(invalid)

    def test_status_transitions_are_durable_typed_and_replayable(self) -> None:
        self.ledger.record(self.decision)
        approved = self.ledger.transition_decision(
            "d1", "approved", changed_at="2026-11-08T10:01:00Z", actor_id="reviewer")
        self.assertEqual(approved.status, "approved")
        self.assertEqual(len(approved.status_history), 1)
        event_count = len(self.log)
        self.assertEqual(self.ledger.transition_decision(
            "d1", "approved", changed_at="2026-11-08T10:01:00Z",
            actor_id="reviewer"), approved)
        self.assertEqual(len(self.log), event_count)
        with self.assertRaises(DecisionTransitionError) as caught:
            self.ledger.transition_decision(
                "d1", "proposed", changed_at="2026-11-08T10:02:00Z",
                actor_id="reviewer")
        self.assertEqual(caught.exception.code, "illegal_status_transition")
        self.assertEqual(len(self.log), event_count)
        replay = DecisionLedger(self.log, lambda: 1_800_000_000_000)
        self.assertEqual(replay.get("d1"), approved)

    def test_competing_status_transitions_do_not_append_an_illegal_history(self) -> None:
        self.ledger.record(self.decision)

        def approve(actor_id: str) -> str:
            try:
                self.ledger.transition_decision(
                    "d1", "approved", changed_at="2026-11-08T10:01:00Z",
                    actor_id=actor_id)
                return "approved"
            except DecisionTransitionError as exc:
                return f"rejected: {exc}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(approve, ("reviewer-1", "reviewer-2")))
        self.assertEqual(sum(item == "approved" for item in outcomes), 1, outcomes)
        self.assertEqual(sum(item.startswith("rejected:") for item in outcomes), 1, outcomes)
        replay = DecisionLedger(self.log, lambda: 1_800_000_000_000).get("d1")
        self.assertIsNotNone(replay)
        self.assertEqual(replay.status, "approved")
        self.assertEqual(len(replay.status_history), 1)
        self.assertEqual(len(self.log.read_types([EventType.DECISION_STATUS_CHANGED])), 1)

    def test_status_history_survives_store_close_reopen_and_chain_verification(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "decisions.db"
            first = EventLog(path)
            ledger = DecisionLedger(first, lambda: 1_800_000_000_000)
            ledger.record(self.decision)
            ledger.transition_decision(
                "d1", "approved", changed_at="2026-11-08T10:01:00Z", actor_id="reviewer")
            ledger.transition_decision(
                "d1", "executed", changed_at="2026-11-08T10:02:00Z", actor_id="operator")
            first.close()

            reopened = EventLog(path)
            try:
                recovered = DecisionLedger(reopened, lambda: 1_800_000_000_000).get("d1")
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered.status, "executed")
                self.assertEqual([step.to_status for step in recovered.status_history],
                                 ["approved", "executed"])
                self.assertTrue(reopened.chain.verify(reopened.read()).ok)
            finally:
                reopened.close()


if __name__ == "__main__":
    unittest.main()
