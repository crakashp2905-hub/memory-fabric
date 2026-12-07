"""NMO Phase I P0 (NMO-025): secure local model loading. Checks the checkpoint-format
allow-list rejects pickle-based and other executable formats, including a file that lies about
its own extension, before any loader reads tensor contents."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from memory_fabric_neural.runtime.checkpoint_security import (
    UnsafeCheckpointError,
    inspect_checkpoint,
    require_safe_checkpoint,
    validate_tensor_shape,
)


class RejectedFormats(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _write(self, name: str, data: bytes) -> Path:
        p = self.root / name
        p.write_bytes(data)
        return p

    def test_a_torch_bin_file_is_rejected_by_extension_alone(self) -> None:
        path = self._write("model.bin", b"\x80\x04anything")
        verdict = inspect_checkpoint(path)
        self.assertFalse(verdict.allowed)
        self.assertIn("pickle", verdict.reason)

    def test_pt_pth_ckpt_pkl_and_py_are_all_rejected(self) -> None:
        for ext in (".pt", ".pth", ".ckpt", ".pkl", ".py"):
            path = self._write(f"model{ext}", b"irrelevant content")
            self.assertFalse(inspect_checkpoint(path).allowed, f"{ext} should be rejected")

    def test_require_safe_checkpoint_raises_for_a_rejected_format(self) -> None:
        path = self._write("model.bin", b"data")
        with self.assertRaises(UnsafeCheckpointError):
            require_safe_checkpoint(path)


class RenamedFileIsNotTrustedByExtension(unittest.TestCase):
    """The core threat this module exists for: a `.safetensors`-named file that is actually a
    pickle payload. Extension alone must never be the whole check."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_a_pickle_payload_renamed_to_safetensors_is_still_rejected(self) -> None:
        path = self.root / "model.safetensors"
        path.write_bytes(b"\x80\x04" + b"malicious pickle opcode stream")
        verdict = inspect_checkpoint(path)
        self.assertFalse(verdict.allowed)
        self.assertIn("pickle", verdict.reason)

    def test_a_pickle_payload_renamed_to_gguf_is_still_rejected(self) -> None:
        path = self.root / "model.gguf"
        path.write_bytes(b"\x80\x03" + b"malicious pickle opcode stream")
        self.assertFalse(inspect_checkpoint(path).allowed)


class AllowedFormats(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_a_safetensors_file_without_pickle_magic_is_allowed(self) -> None:
        path = self.root / "model.safetensors"
        path.write_bytes((8).to_bytes(8, "little") + b'{"a":1}' + b"\x00" * 10)
        verdict = inspect_checkpoint(path)
        self.assertTrue(verdict.allowed)

    def test_a_gguf_file_with_correct_magic_is_allowed(self) -> None:
        path = self.root / "model.gguf"
        path.write_bytes(b"GGUF" + b"\x00" * 20)
        self.assertTrue(inspect_checkpoint(path).allowed)

    def test_a_gguf_named_file_with_wrong_magic_is_rejected(self) -> None:
        path = self.root / "model.gguf"
        path.write_bytes(b"NOPE" + b"\x00" * 20)
        self.assertFalse(inspect_checkpoint(path).allowed)

    def test_require_safe_checkpoint_does_not_raise_for_an_allowed_format(self) -> None:
        path = self.root / "model.safetensors"
        path.write_bytes((8).to_bytes(8, "little") + b'{"a":1}')
        require_safe_checkpoint(path)  # no exception


class UnknownAndMissingFiles(unittest.TestCase):
    def test_an_unrecognized_extension_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.weird"
            path.write_bytes(b"data")
            self.assertFalse(inspect_checkpoint(path).allowed)

    def test_a_missing_file_is_rejected_not_raised(self) -> None:
        verdict = inspect_checkpoint(Path("/nonexistent/model.safetensors"))
        self.assertFalse(verdict.allowed)
        self.assertIn("does not exist", verdict.reason)


class TensorShapeValidation(unittest.TestCase):
    """checklist 8.2: 'validate tensor sizes/shapes ... before allocation.'"""

    def test_a_reasonable_shape_is_accepted(self) -> None:
        validate_tensor_shape((1024, 1024))  # no exception

    def test_a_shape_exceeding_the_element_cap_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            validate_tensor_shape((1_000_000, 1_000_000, 1_000_000))

    def test_a_negative_dimension_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            validate_tensor_shape((-1, 10))

    def test_an_empty_shape_is_accepted_as_a_scalar(self) -> None:
        validate_tensor_shape(())

    def test_a_custom_lower_cap_is_honored(self) -> None:
        with self.assertRaises(ValueError):
            validate_tensor_shape((100, 100), max_elements=1000)
        validate_tensor_shape((10, 10), max_elements=1000)


class AdversarialFuzzing(unittest.TestCase):
    """checklist 8.2 (NMO-182): 'adversarial fuzzing.' inspect_checkpoint() never deserializes
    its input -- it only reads a header and an extension -- so this needs no real model or
    deployment to fuzz meaningfully: random bytes, random extensions, and random combinations
    of the two are exactly the inputs an attacker fully controls (a malicious model ID, a
    poisoned cache). Both invariants checked here are the module's own safety contract, not
    guessed: inspect_checkpoint() never raises (checklist: 'a verdict, not an exception'), and
    it never allows pickle-opcode magic bytes through under any extension."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_random_header_bytes_under_every_extension_never_crash_inspection(self) -> None:
        import random

        rng = random.Random(0)
        extensions = [".bin", ".pt", ".pth", ".ckpt", ".pkl", ".h5", ".py",
                      ".safetensors", ".gguf", ".exe", ".dat", ""]
        for trial in range(300):
            ext = rng.choice(extensions)
            length = rng.randrange(0, 64)
            data = bytes(rng.randrange(256) for _ in range(length))
            path = self.root / f"fuzz-{trial}{ext}"
            path.write_bytes(data)
            verdict = inspect_checkpoint(path)  # must never raise
            self.assertIsInstance(verdict.allowed, bool)

    def test_pickle_magic_bytes_are_never_allowed_under_any_extension(self) -> None:
        import random

        rng = random.Random(1)
        pickle_magics = [b"\x80\x02", b"\x80\x03", b"\x80\x04", b"\x80\x05"]
        extensions = [".safetensors", ".gguf", ".bin", ".ckpt", ".weights", ""]
        for trial in range(100):
            magic = rng.choice(pickle_magics)
            ext = rng.choice(extensions)
            padding = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 16)))
            path = self.root / f"spoofed-{trial}{ext}"
            path.write_bytes(magic + padding)
            verdict = inspect_checkpoint(path)
            self.assertFalse(verdict.allowed,
                              f"pickle magic {magic!r} under extension {ext!r} was allowed")

    def test_random_tensor_shapes_never_allocate_past_the_cap_or_crash(self) -> None:
        import random

        rng = random.Random(2)
        for _ in range(300):
            ndim = rng.randrange(0, 6)
            shape = tuple(rng.randrange(-5, 1_000_000_000) for _ in range(ndim))
            try:
                validate_tensor_shape(shape)
            except ValueError:
                continue  # rejecting is always an acceptable outcome; never a crash


if __name__ == "__main__":
    unittest.main()
