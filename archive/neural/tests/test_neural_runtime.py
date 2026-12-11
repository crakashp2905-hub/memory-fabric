"""NMO Phase I P0: NeuralRuntime interface, capability negotiation, lifecycle (checklist 3.1).
Exercised against memory_fabric_neural's pure-stdlib reference backend -- see
reference_backend.py's module docstring for why no real transformer backend runs in this
environment, and research/checklist/nmo-ledger.json for what that leaves BLOCKED/NOT_STARTED."""

from __future__ import annotations

import unittest

from memory_fabric_neural.runtime.base import NeuralRuntime
from memory_fabric_neural.runtime.capabilities import UnsupportedHookError
from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime


class CapabilityNegotiation(unittest.TestCase):
    def test_supported_and_unsupported_hooks_are_both_reported(self) -> None:
        rt = ReferenceRuntime()
        caps = rt.capabilities()
        self.assertTrue(caps.supports("residual_stream"))
        self.assertTrue(caps.supports("mlp_post"))
        self.assertFalse(caps.supports("attention_output"))
        self.assertIn("reason", repr(caps.capabilities["attention_output"]))

    def test_requesting_an_unsupported_hook_raises_before_any_forward_pass(self) -> None:
        rt = ReferenceRuntime()
        rt.load()
        with self.assertRaises(UnsupportedHookError):
            rt.forward_with_hooks([0, 1], ("attention_output",))

    def test_capabilities_are_answerable_before_load(self) -> None:
        rt = ReferenceRuntime()
        self.assertFalse(rt.is_loaded)
        self.assertTrue(rt.capabilities().supports("residual_stream"))


class Lifecycle(unittest.TestCase):
    def test_forward_before_load_raises(self) -> None:
        rt = ReferenceRuntime()
        with self.assertRaises(RuntimeError):
            rt.forward_with_hooks([0], ())

    def test_load_and_unload_are_idempotent(self) -> None:
        rt = ReferenceRuntime()
        rt.load()
        rt.load()  # no error
        self.assertTrue(rt.is_loaded)
        rt.unload()
        rt.unload()  # no error even though already unloaded
        self.assertFalse(rt.is_loaded)

    def test_context_manager_unloads_on_exception(self) -> None:
        rt = ReferenceRuntime()
        with self.assertRaises(ValueError):
            with rt as loaded:
                self.assertTrue(loaded.is_loaded)
                raise ValueError("boom")
        self.assertFalse(rt.is_loaded)

    def test_resource_estimate_is_available_before_load(self) -> None:
        rt = ReferenceRuntime()
        est = rt.estimate_resources()
        self.assertGreater(est.approx_bytes, 0)
        self.assertEqual(est.device, "cpu")


class Determinism(unittest.TestCase):
    def test_same_tokens_same_seed_give_bit_identical_output(self) -> None:
        rt1, rt2 = ReferenceRuntime(), ReferenceRuntime()
        rt1.load()
        rt2.load()
        out1 = rt1.forward_with_hooks([1, 2, 3], ()).output
        out2 = rt2.forward_with_hooks([1, 2, 3], ()).output
        self.assertEqual(out1, out2)

    def test_out_of_vocab_token_raises_rather_than_silently_wrapping(self) -> None:
        rt = ReferenceRuntime(vocab_size=4)
        rt.load()
        with self.assertRaises(ValueError):
            rt.forward_with_hooks([99], ())


class RuntimeIsAnAbstractContract(unittest.TestCase):
    def test_neural_runtime_cannot_be_instantiated_directly(self) -> None:
        from memory_fabric_neural.runtime.registry import ModelIdentity

        identity = ModelIdentity(name="x", weight_sha256="a", tokenizer_sha256="b",
                                  arch_hash="c", precision="fp32", device="cpu", seed=0)
        with self.assertRaises(TypeError):
            NeuralRuntime(identity)  # abstract methods unimplemented


if __name__ == "__main__":
    unittest.main()
