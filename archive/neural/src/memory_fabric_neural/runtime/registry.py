"""Model registry (checklist 3.1): identity, not weights. A ModelIdentity is what gets written
into a trace or receipt; it never carries the weights themselves, only digests of them, so a
trace is reproducible-by-reference without duplicating gigabytes of tensors into the event log."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelIdentity:
    name: str
    weight_sha256: str
    tokenizer_sha256: str
    arch_hash: str
    precision: str
    device: str
    seed: int
    sampling: dict[str, float | int | bool | str] = field(default_factory=dict)

    def digest(self) -> str:
        """A single short reference for this exact (weights, tokenizer, arch, precision,
        device, seed, sampling) tuple -- what a trace or receipt actually stores."""
        payload = "|".join([
            self.name, self.weight_sha256, self.tokenizer_sha256, self.arch_hash,
            self.precision, self.device, str(self.seed),
            ",".join(f"{k}={v}" for k, v in sorted(self.sampling.items())),
        ])
        return hashlib.sha256(payload.encode()).hexdigest()


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
