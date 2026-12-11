"""Secure local model loading (checklist 3.1, NMO-025): 'reject executable/untrusted checkpoint
formats and unapproved remote code.' This runs before any backend (reference or real) reads a
checkpoint's tensor contents -- it only inspects the file's format, never deserializes it.

The risk this guards against is real and well known: `torch.load` (and plain `pickle.load`) on
a `.bin`/`.pt`/`.ckpt` file executes arbitrary Python via the pickle protocol's `__reduce__`
hook, including for a file an attacker fully controls (a malicious model ID, a poisoned
cache). `safetensors` and `gguf` do not: they are flat tensor containers with no executable
opcodes. This module allow-lists formats, not individual files, and never partially trusts an
ambiguous one."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

#: Safe: pure tensor containers, no embedded code path.
ALLOWED_EXTENSIONS = (".safetensors", ".gguf")

#: Rejected outright: pickle-based or otherwise able to execute code on load. A read-only
#: lookup table (checklist 8.4: 'no ... implicit global model state').
REJECTED_EXTENSIONS = MappingProxyType({
    ".bin": "pickle-based (torch.load); can execute arbitrary code via __reduce__",
    ".pt": "pickle-based (torch.load); can execute arbitrary code via __reduce__",
    ".pth": "pickle-based (torch.load); can execute arbitrary code via __reduce__",
    ".ckpt": "pickle-based checkpoint format; can execute arbitrary code via __reduce__",
    ".pkl": "raw pickle; can execute arbitrary code via __reduce__",
    ".h5": "HDF5 with Lambda-layer deserialization has a known arbitrary-code-execution path",
    ".py": "executable remote code, not a checkpoint",
})

#: Magic bytes for formats this module can positively identify, independent of the extension
#: (checklist: don't trust a renamed file). None means "accept by extension alone" (safetensors
#: has no fixed magic -- its header is a JSON length prefix, checked separately below).
PICKLE_MAGIC = (b"\x80\x02", b"\x80\x03", b"\x80\x04", b"\x80\x05")  # pickle protocol opcodes
GGUF_MAGIC = b"GGUF"


@dataclass(frozen=True)
class CheckpointVerdict:
    path: str
    allowed: bool
    reason: str


def _looks_like_pickle(data: bytes) -> bool:
    return data[:2] in PICKLE_MAGIC


def inspect_checkpoint(path: Path) -> CheckpointVerdict:
    """Never raises on an untrusted file; a disallowed checkpoint is a verdict, not an
    exception, so a caller can log/report it without special-casing exception handling for
    something that is an expected, common outcome (a user pointed at the wrong file)."""
    suffix = path.suffix.lower()
    path_str = str(path)

    if suffix in REJECTED_EXTENSIONS:
        return CheckpointVerdict(path_str, False, REJECTED_EXTENSIONS[suffix])

    if not path.exists():
        return CheckpointVerdict(path_str, False, "file does not exist")

    try:
        header = path.open("rb").read(8)
    except OSError as exc:
        return CheckpointVerdict(path_str, False, f"could not read file: {exc}")

    if _looks_like_pickle(header):
        return CheckpointVerdict(
            path_str, False,
            "pickle opcode magic bytes detected regardless of extension "
            f"({suffix!r} claimed a safe format but the content is not one)"
        )

    if suffix == ".gguf":
        if header[:4] != GGUF_MAGIC:
            return CheckpointVerdict(path_str, False,
                                      f"extension claims gguf but magic bytes are {header[:4]!r}")
        return CheckpointVerdict(path_str, True, "gguf magic bytes confirmed")

    if suffix == ".safetensors":
        # safetensors' header is an 8-byte little-endian length of a trailing JSON header; a
        # pickle file never starts this way (checked above), so this is a weak but useful
        # positive signal, not the full validation a real loader still performs itself.
        return CheckpointVerdict(path_str, True, "safetensors extension, no pickle magic")

    return CheckpointVerdict(path_str, False, f"extension {suffix!r} is not on the allow-list "
                              f"{ALLOWED_EXTENSIONS}")


def require_safe_checkpoint(path: Path) -> None:
    verdict = inspect_checkpoint(path)
    if not verdict.allowed:
        raise UnsafeCheckpointError(verdict)


#: checklist 8.2: 'validate tensor sizes/shapes ... before allocation.' A sane upper bound on
#: element count for one declared tensor shape, checked before any buffer is allocated for it --
#: a malicious or corrupted header claiming an enormous shape must be rejected, not allocated.
MAX_TENSOR_ELEMENTS = 10_000_000_000  # ~40GB at fp32; a deliberately generous but finite cap


def validate_tensor_shape(shape: tuple[int, ...], *,
                           max_elements: int = MAX_TENSOR_ELEMENTS) -> None:
    if any(d < 0 for d in shape):
        raise ValueError(f"tensor shape {shape} has a negative dimension")
    if not shape:
        return
    count = 1
    for d in shape:
        count *= d
        if count > max_elements:
            raise ValueError(f"declared tensor shape {shape} has {count} elements, "
                              f"exceeding the {max_elements} cap -- refusing to allocate")


class UnsafeCheckpointError(ValueError):
    def __init__(self, verdict: CheckpointVerdict) -> None:
        super().__init__(f"refusing to load {verdict.path!r}: {verdict.reason}")
        self.verdict = verdict
