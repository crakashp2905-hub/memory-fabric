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


if __name__ == "__main__":
    unittest.main()
