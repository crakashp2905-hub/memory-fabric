"""NMO Phase III P0 (NMO-086/087): memory-to-component and component-to-claim binding."""

from __future__ import annotations

import unittest

from memory_fabric_neural.capture.schema import SCHEMA_ID, ExecutionTrace, TokenProvenance
from memory_fabric_neural.provenance.binding import (
    bind_components_to_claim,
    bind_memories_to_components,
)


def _trace_with_memory_and_activation() -> ExecutionTrace:
    activations = [
        {"hook_point": "mlp_post", "layer": 0, "shape": [1], "token_span": [0, 1], "values": [1.0]},
        {"hook_point": "mlp_post", "layer": 0, "shape": [1], "token_span": [1, 2], "values": [2.0]},
    ]
    provenance = [TokenProvenance((0, 1), "retrieved_memory", memory_id="mem-a")]
    return ExecutionTrace(schema_id=SCHEMA_ID, execution_id="e", tenant="t", model_digest="d",
                           tokens=[1, 2], hook_points=("mlp_post",), activations=activations,
                           token_provenance=provenance)


class MemoryToComponentBinding(unittest.TestCase):
    def test_a_memorys_token_span_binds_to_the_overlapping_activation(self) -> None:
        trace = _trace_with_memory_and_activation()
        bindings = bind_memories_to_components(trace)
        self.assertEqual(len(bindings), 1)
        self.assertEqual(bindings[0].memory_id, "mem-a")
        self.assertEqual(bindings[0].component.token_span, (0, 1))

    def test_a_token_span_with_no_memory_id_produces_no_binding(self) -> None:
        trace = _trace_with_memory_and_activation()
        trace.token_provenance = [TokenProvenance((1, 2), "user_input")]  # no memory_id
        self.assertEqual(bind_memories_to_components(trace), [])

    def test_no_token_provenance_means_no_bindings(self) -> None:
        trace = _trace_with_memory_and_activation()
        trace.token_provenance = []
        self.assertEqual(bind_memories_to_components(trace), [])


class ComponentToClaimBinding(unittest.TestCase):
    def test_components_overlapping_the_claim_span_are_bound_with_a_decision_score(self) -> None:
        trace = _trace_with_memory_and_activation()
        bindings = bind_components_to_claim(trace, claim_span=(1, 2),
                                             decision_score_fn=lambda a: a["values"][0])
        self.assertEqual(len(bindings), 1)
        self.assertEqual(bindings[0].decision_score, 2.0)

    def test_a_claim_span_with_no_overlap_produces_no_bindings(self) -> None:
        trace = _trace_with_memory_and_activation()
        bindings = bind_components_to_claim(trace, claim_span=(5, 6),
                                             decision_score_fn=lambda a: 0.0)
        self.assertEqual(bindings, [])


if __name__ == "__main__":
    unittest.main()
