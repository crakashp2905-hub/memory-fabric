"""A pure-standard-library reference NeuralRuntime.

This is **not** a transformer and makes no claim to be one. It exists because this execution
environment has no tensor runtime installed and installing one (torch's CPU wheel alone is
~900MB; see the honest-status report for the disk-budget math) was judged too risky to attempt
alongside unrelated in-flight git/CI work on a container with ~5.5GB free. Building and testing
the NeuralRuntime interface, capability negotiation, hook contract and trace schema does not
require a real transformer -- it requires a deterministic, inspectable forward pass with the same
shape of hook points. This backend provides exactly that, and only that: every real-model
qualification task in research/checklist/nmo-ledger.json stays BLOCKED/NOT_STARTED, not DONE,
because this backend ran.

Architecture (deliberately trivial, deterministic, and seeded -- never `random` globally,
per AGENTS.md): token ids index into a fixed embedding table; each of N layers applies one fixed
linear map plus a non-linearity to produce a "residual stream" and an "mlp_post" activation.
"""

from __future__ import annotations

import math
import random

from .base import ForwardResult, HookPayload, Intervention, NeuralRuntime, ResourceEstimate
from .capabilities import Capability, CapabilitySet
from .registry import ModelIdentity, hash_bytes

SUPPORTED_HOOKS = ("residual_stream", "mlp_post")
UNSUPPORTED_HOOKS = ("mlp_pre", "attention_output", "logits")


def _seeded_matrix(rng: random.Random, rows: int, cols: int) -> list[list[float]]:
    return [[rng.uniform(-1.0, 1.0) for _ in range(cols)] for _ in range(rows)]


class ReferenceRuntime(NeuralRuntime):
    """Deterministic toy model: vocab_size tokens, `dim`-wide residual stream, `layers` layers.
    Same (identity.seed, tokens) always produces bit-identical output -- AGENTS.md determinism
    rule, and the basis of the parity test."""

    def __init__(self, *, vocab_size: int = 64, dim: int = 8, layers: int = 3,
                 identity: ModelIdentity | None = None) -> None:
        self.vocab_size = vocab_size
        self.dim = dim
        self.layers = layers
        rng = random.Random(0)  # architecture itself is fixed; `identity.seed` seeds inference
        self._embedding = _seeded_matrix(rng, vocab_size, dim)
        self._layer_weights = [_seeded_matrix(rng, dim, dim) for _ in range(layers)]
        weight_digest = hash_bytes(repr((self._embedding, self._layer_weights)).encode())
        identity = identity or ModelIdentity(
            name="reference-toy-v1", weight_sha256=weight_digest,
            tokenizer_sha256=hash_bytes(f"vocab={vocab_size}".encode()),
            arch_hash=hash_bytes(f"dim={dim},layers={layers}".encode()),
            precision="fp64-python-float", device="cpu", seed=0, sampling={},
        )
        super().__init__(identity)

    def capabilities(self) -> CapabilitySet:
        caps = {name: Capability(name, True) for name in SUPPORTED_HOOKS}
        caps.update({
            name: Capability(name, False, reason="reference backend has no attention/logit head")
            for name in UNSUPPORTED_HOOKS
        })
        return CapabilitySet(caps)

    def estimate_resources(self) -> ResourceEstimate:
        n_params = self.vocab_size * self.dim + self.layers * self.dim * self.dim
        return ResourceEstimate(approx_bytes=n_params * 8, device="cpu",
                                 note="pure-Python float list, not a real tensor allocator")

    def _do_load(self) -> None:
        pass  # weights are already materialized in __init__; nothing to page in

    def _do_unload(self) -> None:
        pass  # nothing external (no file handles, no device memory) to release

    def _mlp(self, vec: list[float], weights: list[list[float]]) -> list[float]:
        out = [sum(w * x for w, x in zip(row, vec)) for row in weights]
        return [math.tanh(v) for v in out]  # non-linearity, so layers aren't a no-op composition

    def _resolve_replacement(self, iv: Intervention, original: list[float]) -> list[float]:
        if iv.replacement is not None:
            if len(iv.replacement) != len(original):
                raise ValueError(f"intervention replacement has {len(iv.replacement)} values, "
                                  f"expected {len(original)}")
            full = list(iv.replacement)
        elif iv.kind == "zero":
            full = [0.0] * len(original)
        elif iv.kind == "random":
            rng = random.Random(f"ablation:{iv.hook_point}:{iv.layer}:{iv.token_pos}")
            full = [rng.uniform(-1.0, 1.0) for _ in original]
        else:
            raise ValueError(f"intervention kind {iv.kind!r} needs an explicit `replacement` "
                              f"(derived from real activation statistics, not guessed here)")
        if iv.strength == 1.0:
            return full
        return [(1.0 - iv.strength) * o + iv.strength * r for o, r in zip(original, full)]

    def _do_forward(self, tokens: list[int], hook_points: tuple[str, ...],
                     interventions: tuple[Intervention, ...] = ()) -> ForwardResult:
        captured: list[HookPayload] = []
        for pos, tok in enumerate(tokens):
            if not 0 <= tok < self.vocab_size:
                raise ValueError(f"token {tok} out of range [0, {self.vocab_size})")
        by_site: dict[tuple[str, int, int], Intervention] = {
            (iv.hook_point, iv.layer, iv.token_pos): iv for iv in interventions
        }
        state = [list(self._embedding[tok]) for tok in tokens]
        for layer_idx, weights in enumerate(self._layer_weights):
            new_state = []
            for pos, vec in enumerate(state):
                mlp_out = self._mlp(vec, weights)
                iv = by_site.get(("mlp_post", layer_idx, pos))
                if iv is not None:
                    mlp_out = self._resolve_replacement(iv, mlp_out)
                residual = [v + m for v, m in zip(vec, mlp_out)]  # residual connection
                iv = by_site.get(("residual_stream", layer_idx, pos))
                if iv is not None:
                    residual = self._resolve_replacement(iv, residual)
                new_state.append(residual)
                if "mlp_post" in hook_points:
                    captured.append(HookPayload("mlp_post", layer_idx, (self.dim,), (pos, pos + 1), mlp_out))
                if "residual_stream" in hook_points:
                    captured.append(HookPayload("residual_stream", layer_idx, (self.dim,), (pos, pos + 1), residual))
            state = new_state
        output = [sum(vec) / len(vec) for vec in state]  # one scalar "logit-ish" summary per token
        return ForwardResult(output=output, captured=captured)
