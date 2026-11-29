"""Capability negotiation (checklist 3.1: 'discover architecture, supported hook points and
runtime limitations'). A NeuralRuntime does not promise every hook point exists; callers ask
first and get a typed answer, never a late AttributeError or a silent no-op hook."""

from __future__ import annotations

from dataclasses import dataclass

#: The hook points this subsystem knows how to name. A runtime may support any subset.
HOOK_POINTS = (
    "residual_stream",
    "mlp_pre",
    "mlp_post",
    "attention_output",
    "logits",
)


@dataclass(frozen=True)
class Capability:
    """Whether one hook point is usable on this runtime, and why not if it isn't."""

    hook_point: str
    supported: bool
    reason: str = ""

    def __post_init__(self) -> None:
        if self.hook_point not in HOOK_POINTS:
            raise ValueError(f"unknown hook point {self.hook_point!r}; known: {HOOK_POINTS}")
        if not self.supported and not self.reason:
            raise ValueError(f"unsupported capability {self.hook_point!r} must state a reason")


@dataclass(frozen=True)
class CapabilitySet:
    """The full negotiated answer for one runtime instance."""

    capabilities: dict[str, Capability]

    def supports(self, hook_point: str) -> bool:
        cap = self.capabilities.get(hook_point)
        return cap is not None and cap.supported

    def require(self, hook_point: str) -> None:
        if not self.supports(hook_point):
            cap = self.capabilities.get(hook_point)
            reason = cap.reason if cap else "hook point not negotiated by this runtime"
            raise UnsupportedHookError(hook_point, reason)

    def supported_hook_points(self) -> tuple[str, ...]:
        return tuple(name for name, cap in self.capabilities.items() if cap.supported)


class UnsupportedHookError(RuntimeError):
    def __init__(self, hook_point: str, reason: str) -> None:
        super().__init__(f"hook point {hook_point!r} is not supported here: {reason}")
        self.hook_point = hook_point
        self.reason = reason
