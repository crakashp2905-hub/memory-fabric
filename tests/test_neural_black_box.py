"""NMO checklist 1/3 (NMO-008): black-box fallback -- tier negotiation, the forbidden-claim
guard, and output-only external-memory counterfactuals that never touch hooked activations."""

from __future__ import annotations

import unittest

from memory_fabric_neural.runtime.black_box import (
    HiddenStateClaimError,
    assert_no_hidden_state_claim,
    negotiate_tier,
    run_black_box_counterfactual,
)
from memory_fabric_neural.runtime.capabilities import Capability, CapabilitySet
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime


class TierNegotiation(unittest.TestCase):
    def test_a_runtime_with_no_supported_hooks_negotiates_l1(self) -> None:
        caps = CapabilitySet({
            "logits": Capability("logits", supported=False, reason="no backend installed"),
        })
        self.assertEqual(negotiate_tier(caps), "L1")

    def test_a_runtime_with_any_supported_hook_negotiates_l2(self) -> None:
        rt = ReferenceRuntime()
        self.assertEqual(negotiate_tier(rt.capabilities()), "L2")


class ForbiddenClaimGuard(unittest.TestCase):
    def test_an_explanation_naming_a_hidden_state_term_is_rejected(self) -> None:
        with self.assertRaises(HiddenStateClaimError):
            assert_no_hidden_state_claim("this neuron's activation drove the output")

    def test_an_output_only_explanation_is_accepted(self) -> None:
        assert_no_hidden_state_claim("removing this memory changed the output by 0.4")


class BlackBoxCounterfactualTest(unittest.TestCase):
    def test_counterfactual_is_tier_l1_and_requests_no_hooks(self) -> None:
        rt = ReferenceRuntime()
        rt.load()
        cf = run_black_box_counterfactual(rt, "m1", tokens_with=[1, 2, 3], tokens_without=[1, 2])
        self.assertEqual(cf.tier, "L1")
        self.assertIsInstance(cf.output_with, tuple)

    def test_different_token_sequences_give_a_nonzero_delta(self) -> None:
        rt = ReferenceRuntime()
        rt.load()
        cf = run_black_box_counterfactual(rt, "m1", tokens_with=[5, 6, 7], tokens_without=[1])
        self.assertGreater(cf.output_delta, 0.0)

    def test_tier_cannot_be_constructed_as_anything_but_l1(self) -> None:
        from memory_fabric_neural.runtime.black_box import BlackBoxCounterfactual
        with self.assertRaises(ValueError):
            BlackBoxCounterfactual("m1", (0.0,), (0.0,), tier="L2")


if __name__ == "__main__":
    unittest.main()
