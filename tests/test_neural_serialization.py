"""NMO Phase IX P0 (checklist 11.1: 'serialization ... tests'): ExecutionTrace and
MechanisticReceipt must survive a dict/JSON round trip with no field silently lost or
corrupted -- the shape any storage layer or wire transport will eventually need."""

from __future__ import annotations

import dataclasses
import json
import unittest

from memory_fabric_neural.capture.schema import (
    SCHEMA_ID,
    CaptureCoverage,
    ExecutionTrace,
    RetentionMetadata,
    TokenProvenance,
)
from memory_fabric_neural.provenance.receipts import (
    SCHEMA_ID as RECEIPT_SCHEMA_ID,
    MechanisticReceipt,
    sign,
    verify,
    with_signature,
)


def _trace_to_jsonable(trace: ExecutionTrace) -> dict:
    payload = dataclasses.asdict(trace)
    payload["hook_points"] = list(payload["hook_points"])
    return payload


def _trace_from_jsonable(payload: dict) -> ExecutionTrace:
    payload = dict(payload)
    payload["hook_points"] = tuple(payload["hook_points"])
    payload["memory_input_ids"] = tuple(payload["memory_input_ids"])
    payload["token_provenance"] = [TokenProvenance(**{**tp, "token_span": tuple(tp["token_span"])})
                                    for tp in payload["token_provenance"]]
    if payload["coverage"] is not None:
        cov = payload["coverage"]
        payload["coverage"] = CaptureCoverage(
            requested_hook_points=tuple(cov["requested_hook_points"]),
            captured_hook_points=tuple(cov["captured_hook_points"]),
            missing_hook_points=tuple(cov["missing_hook_points"]),
            errors=tuple(cov["errors"]),
        )
    payload["retention"] = RetentionMetadata(**payload["retention"])
    return ExecutionTrace(**payload)


class ExecutionTraceRoundTrip(unittest.TestCase):
    def test_a_trace_with_every_field_populated_survives_json_round_trip(self) -> None:
        trace = ExecutionTrace(
            schema_id=SCHEMA_ID, execution_id="e1", tenant="tenant-a", model_digest="d",
            tokens=[1, 2, 3], hook_points=("mlp_post",),
            activations=[{"hook_point": "mlp_post", "layer": 0, "shape": [1],
                          "token_span": [0, 1], "values": [1.0]}],
            agent_id="agent-1", event_revision="rev-1", context_receipt_id="ctx-1",
            memory_input_ids=("mem-a", "mem-b"),
            token_provenance=[TokenProvenance((0, 1), "user_input")],
            coverage=CaptureCoverage.from_request(("mlp_post",), ("mlp_post",)),
            retention=RetentionMetadata(erasure_eligible=False, retention_class="extended"),
        )
        blob = json.dumps(_trace_to_jsonable(trace))
        restored = _trace_from_jsonable(json.loads(blob))
        self.assertEqual(restored, trace)

    def test_a_minimal_trace_with_defaults_survives_round_trip(self) -> None:
        trace = ExecutionTrace(schema_id=SCHEMA_ID, execution_id="e1", tenant="t",
                                model_digest="d", tokens=[1], hook_points=())
        blob = json.dumps(_trace_to_jsonable(trace))
        restored = _trace_from_jsonable(json.loads(blob))
        self.assertEqual(restored, trace)


class MechanisticReceiptRoundTrip(unittest.TestCase):
    def test_a_signed_receipt_survives_json_round_trip_and_still_verifies(self) -> None:
        key = b"test-key"
        receipt = MechanisticReceipt(schema_id=RECEIPT_SCHEMA_ID, execution_id="e1", claim="c",
                                      confidence=0.9, tenant="tenant-a", kind="attribution",
                                      score=0.5, controls=("random_site",))
        signed = with_signature(receipt, key)
        blob = json.dumps(dataclasses.asdict(signed))
        restored_dict = json.loads(blob)
        restored_dict["supporting_trace_ids"] = tuple(restored_dict["supporting_trace_ids"])
        restored_dict["controls"] = tuple(restored_dict["controls"])
        if restored_dict["component"] is not None:
            restored_dict["component"] = tuple(restored_dict["component"])
        if restored_dict["uncertainty"] is not None:
            restored_dict["uncertainty"] = tuple(restored_dict["uncertainty"])
        restored = MechanisticReceipt(**restored_dict)
        self.assertEqual(restored, signed)
        self.assertTrue(verify(restored, key))

    def test_sign_over_a_round_tripped_receipt_matches_the_original(self) -> None:
        key = b"test-key"
        receipt = MechanisticReceipt(schema_id=RECEIPT_SCHEMA_ID, execution_id="e1", claim="c",
                                      confidence=0.5)
        blob = json.dumps(dataclasses.asdict(receipt))
        restored_dict = json.loads(blob)
        restored_dict["supporting_trace_ids"] = tuple(restored_dict["supporting_trace_ids"])
        restored_dict["controls"] = tuple(restored_dict["controls"])
        restored = MechanisticReceipt(**restored_dict)
        self.assertEqual(sign(receipt, key), sign(restored, key))


if __name__ == "__main__":
    unittest.main()
