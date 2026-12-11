"""NeuralRuntime: the common interface every backend (reference, or a real transformer backend
added later under the optional `backends` extra) implements. Checklist 3.1: 'implement common
NeuralRuntime interface and capability negotiation', 'estimate resource needs before loading;
manage lifecycle, unload, timeout and cancellation', 'secure local model loading'.

No concrete backend in this module loads untrusted data by path alone: `load()` takes a
pre-resolved identity, and a real backend is responsible for its own checkpoint-format allow-list
(checklist 3.1: 'reject executable/untrusted checkpoint formats') before this interface is ever
reached -- this module only defines the contract, not a loader.
"""

from __future__ import annotations

import abc

from .capabilities import CapabilitySet
from .registry import ModelIdentity


class HookPayload:
    """One captured activation. `values` is a nested list of floats (never a tensor object),
    so a trace is serializable with the standard library alone -- see capture/schema.py."""

    __slots__ = ("hook_point", "layer", "shape", "token_span", "values")

    def __init__(self, hook_point: str, layer: int, shape: tuple[int, ...],
                 token_span: tuple[int, int], values: list) -> None:
        self.hook_point = hook_point
        self.layer = layer
        self.shape = shape
        self.token_span = token_span
        self.values = values


class ForwardResult:
    """The result of one forward pass: the model's own output plus whatever hooks captured.
    `output` must be identical whether or not `hooks` was non-empty -- that equality is the
    instrumented-vs-uninstrumented parity test (checklist 3.1 final bullet)."""

    __slots__ = ("output", "captured")

    def __init__(self, output: list[float], captured: list[HookPayload]) -> None:
        self.output = output
        self.captured = captured


class ResourceEstimate:
    __slots__ = ("approx_bytes", "device", "note")

    def __init__(self, approx_bytes: int, device: str, note: str = "") -> None:
        self.approx_bytes = approx_bytes
        self.device = device
        self.note = note


class Intervention:
    """One causal edit to apply during a forward pass (checklist 4.4): replace the activation
    at (hook_point, layer, token_pos) with `replacement`, or derive it from `kind` if no
    replacement is given. Applies only to that one forward call -- a backend must never let an
    intervention touch its own stored weights (checklist: 'no permanent weight modification').

    `strength` (checklist 4.4, NMO-072: 'intervention strength and dose-response') blends the
    original activation and the replacement: final = (1-strength)*original + strength*replacement.
    1.0 (the default) is a full replacement, matching every intervention built before this field
    existed; 0.0 is a no-op dose used as the dose-response curve's own zero point."""

    __slots__ = ("hook_point", "layer", "token_pos", "kind", "replacement", "strength")

    KINDS = ("zero", "mean", "random", "resample", "matched_input")

    def __init__(self, hook_point: str, layer: int, token_pos: int, kind: str,
                 replacement: list[float] | None = None, strength: float = 1.0) -> None:
        if kind not in self.KINDS:
            raise ValueError(f"unknown intervention kind {kind!r}; known: {self.KINDS}")
        if not 0.0 <= strength <= 1.0:
            raise ValueError(f"strength must be in [0, 1], got {strength}")
        self.hook_point = hook_point
        self.layer = layer
        self.token_pos = token_pos
        self.kind = kind
        self.replacement = replacement
        self.strength = strength


class NeuralRuntime(abc.ABC):
    """A loaded (or loadable) model plus the ability to run it with named hooks attached.
    Lifecycle: estimate_resources() -> load() -> forward_with_hooks()* -> unload().
    Calling forward_with_hooks() before load(), or after unload(), is a programming error and
    raises RuntimeError rather than silently loading or returning stale state."""

    def __init__(self, identity: ModelIdentity) -> None:
        self._identity = identity
        self._loaded = False

    @property
    def identity(self) -> ModelIdentity:
        return self._identity

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @abc.abstractmethod
    def capabilities(self) -> CapabilitySet:
        """Which hook points this runtime can actually attach to, and why not for the rest.
        Must be answerable before load() (checklist: 'discover ... before loading')."""

    @abc.abstractmethod
    def estimate_resources(self) -> ResourceEstimate:
        """Checklist: 'estimate resource needs before loading'. Called before load()."""

    @abc.abstractmethod
    def _do_load(self) -> None: ...

    @abc.abstractmethod
    def _do_unload(self) -> None: ...

    @abc.abstractmethod
    def _do_forward(self, tokens: list[int], hook_points: tuple[str, ...],
                     interventions: tuple["Intervention", ...] = ()) -> ForwardResult: ...

    def load(self) -> None:
        if self._loaded:
            return
        self._do_load()
        self._loaded = True

    def unload(self) -> None:
        """Idempotent and safe to call after an error (checklist: 'clean up hooks on success,
        error, cancellation and worker crash') -- a backend's _do_unload must not raise if some
        of its hooks were already removed."""
        if not self._loaded:
            return
        self._do_unload()
        self._loaded = False

    def forward_with_hooks(self, tokens: list[int], hook_points: tuple[str, ...] = ()) -> ForwardResult:
        if not self._loaded:
            raise RuntimeError("forward_with_hooks() called before load()")
        caps = self.capabilities()
        for hp in hook_points:
            caps.require(hp)
        return self._do_forward(tokens, hook_points)

    def forward_with_intervention(self, tokens: list[int], hook_points: tuple[str, ...],
                                   interventions: tuple["Intervention", ...]) -> ForwardResult:
        """Checklist 4.4: causal intervention engine. Runs one forward pass with each
        Intervention applied in-place at its (hook_point, layer, token_pos); the model's stored
        weights are never touched, so a baseline forward_with_hooks() call made right after this
        one is unaffected -- callers should verify that themselves (checklist: 'verify baseline
        restoration after every intervention'); see archive/neural/tests/test_neural_causality.py."""
        if not self._loaded:
            raise RuntimeError("forward_with_intervention() called before load()")
        caps = self.capabilities()
        for hp in set(hook_points) | {iv.hook_point for iv in interventions}:
            caps.require(hp)
        return self._do_forward(tokens, hook_points, interventions)

    def __enter__(self) -> "NeuralRuntime":
        self.load()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.unload()
