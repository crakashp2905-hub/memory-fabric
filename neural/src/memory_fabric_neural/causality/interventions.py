"""Causal intervention engine (checklist 4.4, P0): ablation and activation patching, with the
controls and restoration check the checklist asks for. Everything here calls
NeuralRuntime.forward_with_intervention -- it never reaches into a runtime's weights, so
'verify baseline restoration after every intervention' is checked, not merely assumed."""

from __future__ import annotations

import random
from dataclasses import dataclass

from ..runtime.base import Intervention, NeuralRuntime


@dataclass
class InterventionResult:
    baseline_output: list[float]
    intervened_output: list[float]
    restored_output: list[float]
    effect: list[float]  # element-wise intervened - baseline

    @property
    def baseline_restored(self) -> bool:
        """checklist 4.4: 'verify baseline restoration after every intervention'."""
        return self.restored_output == self.baseline_output

    @property
    def effect_magnitude(self) -> float:
        return sum(abs(e) for e in self.effect)


def run_ablation(runtime: NeuralRuntime, tokens: list[int], *, hook_point: str, layer: int,
                  token_pos: int, kind: str, replacement: list[float] | None = None) -> InterventionResult:
    """One ablation at one site, plus the before/after/restored triple needed to show the effect
    is real and that nothing about the runtime's own state changed."""
    baseline = runtime.forward_with_hooks(tokens, ()).output
    iv = Intervention(hook_point, layer, token_pos, kind, replacement)
    intervened = runtime.forward_with_intervention(tokens, (), (iv,)).output
    restored = runtime.forward_with_hooks(tokens, ()).output
    effect = [a - b for a, b in zip(intervened, baseline)]
    return InterventionResult(baseline, intervened, restored, effect)


def run_activation_patch(runtime: NeuralRuntime, clean_tokens: list[int], corrupted_tokens: list[int],
                          *, hook_point: str, layer: int, token_pos: int) -> InterventionResult:
    """checklist 4.4: 'activation patching between matched clean/corrupted contexts with explicit
    token alignment.' Requires len(clean_tokens) == len(corrupted_tokens) so token_pos means the
    same position in both -- this is the token alignment the checklist asks to be explicit."""
    if len(clean_tokens) != len(corrupted_tokens):
        raise ValueError("clean and corrupted contexts must have the same length for a token-"
                          "aligned patch; pad or truncate before calling this")
    corrupted_trace = runtime.forward_with_hooks(corrupted_tokens, (hook_point,))
    patch_source = next(
        (a.values for a in corrupted_trace.captured
         if a.hook_point == hook_point and a.layer == layer and a.token_span == (token_pos, token_pos + 1)),
        None,
    )
    if patch_source is None:
        raise ValueError(f"no activation captured at ({hook_point}, layer={layer}, pos={token_pos}) "
                          f"on the corrupted context")
    return run_ablation(runtime, clean_tokens, hook_point=hook_point, layer=layer,
                         token_pos=token_pos, kind="resample", replacement=patch_source)


def random_site_control(runtime: NeuralRuntime, tokens: list[int], *, hook_point: str,
                         real_layer: int, real_token_pos: int, kind: str, rng: random.Random,
                         num_layers: int) -> InterventionResult:
    """checklist 4.4: 'include ... random neurons ... controls.' Runs the same kind of
    intervention at a different, randomly chosen site, so a caller can check the real site's
    effect is larger than this control's -- specificity evidence, not just 'something changed.'"""
    other_layers = [l for l in range(num_layers) if l != real_layer] or [real_layer]
    control_layer = rng.choice(other_layers)
    control_pos = rng.randrange(len(tokens))
    return run_ablation(runtime, tokens, hook_point=hook_point, layer=control_layer,
                         token_pos=control_pos, kind=kind)


def necessity_test(result: InterventionResult, *, control: InterventionResult,
                    threshold: float = 0.0) -> bool:
    """checklist 4.4: 'test necessity ... under explicitly stated assumptions.' Assumption
    stated here: a site is necessary for the observed output only if ablating it changes the
    output by strictly more than the random-site control does (not just by more than zero)."""
    return result.effect_magnitude > control.effect_magnitude + threshold
