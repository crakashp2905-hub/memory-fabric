"""ActivationRecorder: the thing a caller actually uses (checklist 3.2, 3.9: parity test).
Runs a forward pass with hooks, builds a validated ExecutionTrace, and can check that
instrumenting the model never changed what it computed."""

from __future__ import annotations

from ..runtime.base import NeuralRuntime
from .schema import ExecutionTrace, validate_trace


class InvalidTraceError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class ActivationRecorder:
    def __init__(self, runtime: NeuralRuntime, *, tenant: str) -> None:
        self.runtime = runtime
        self.tenant = tenant

    def record(self, tokens: list[int], hook_points: tuple[str, ...]) -> ExecutionTrace:
        result = self.runtime.forward_with_hooks(tokens, hook_points)
        trace = ExecutionTrace.from_forward_result(
            tenant=self.tenant, identity=self.runtime.identity, tokens=tokens,
            hook_points=hook_points, result=result,
        )
        problems = validate_trace(trace, expected_hook_points=hook_points)
        if problems:
            raise InvalidTraceError(problems)
        return trace

    def check_parity(self, tokens: list[int], hook_points: tuple[str, ...]) -> bool:
        """Checklist 3.1 final bullet: 'implement instrumented versus uninstrumented inference
        parity tests on identical configurations.' Returns True iff attaching hooks did not
        change the model's own output."""
        uninstrumented = self.runtime.forward_with_hooks(tokens, ())
        instrumented = self.runtime.forward_with_hooks(tokens, hook_points)
        return uninstrumented.output == instrumented.output
