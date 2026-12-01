"""Causal intervention engine (checklist 4.4, P0): ablation and activation patching, with the
controls and restoration check the checklist asks for. Everything here calls
NeuralRuntime.forward_with_intervention -- it never reaches into a runtime's weights, so
'verify baseline restoration after every intervention' is checked, not merely assumed."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable

from ..capture.schema import ExecutionTrace
from ..profiling.stats import neuron_stats
from ..runtime.base import Intervention, NeuralRuntime


#: checklist 3.3: "version execution, trace, component, intervention and analysis schemas" --
#: Intervention/InterventionResult above are plain runtime objects with no schema_id of their
#: own; this is the versioned, serializable envelope a caller persists or exports.
INTERVENTION_SCHEMA_ID = "memory-fabric-neural.intervention-record.v1"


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

    @property
    def effect_direction(self) -> int:
        """checklist 4.4: 'record ... effect direction.' +1/-1 for a net increase/decrease,
        0 for a null intervention (sum of a signed, element-wise effect is itself signed, but
        callers should not have to re-derive this from the raw vector each time)."""
        total = sum(self.effect)
        if total > 0:
            return 1
        if total < 0:
            return -1
        return 0


class BudgetExhaustedError(RuntimeError):
    pass


@dataclass
class InterventionBudget:
    """checklist 4.4: 'record ... budget.' A cap on how many interventions a caller may run in
    one session; consume() raises once exhausted rather than letting a caller run interventions
    indefinitely with no accounting."""

    limit: int
    spent: int = 0

    def consume(self, n: int = 1) -> None:
        if self.spent + n > self.limit:
            raise BudgetExhaustedError(
                f"intervention budget exhausted: {self.spent}/{self.limit} spent, "
                f"{n} more requested")
        self.spent += n

    @property
    def remaining(self) -> int:
        return self.limit - self.spent


@dataclass
class InterventionRecord:
    """The versioned, serializable form of one intervention and its result."""

    intervention: dict
    result: dict
    schema_id: str = INTERVENTION_SCHEMA_ID

    @classmethod
    def from_intervention(cls, iv: Intervention,
                           result: InterventionResult) -> "InterventionRecord":
        return cls(
            intervention={"hook_point": iv.hook_point, "layer": iv.layer,
                          "token_pos": iv.token_pos, "kind": iv.kind,
                          "replacement": iv.replacement, "strength": iv.strength},
            result={"baseline_output": result.baseline_output,
                    "intervened_output": result.intervened_output,
                    "restored_output": result.restored_output, "effect": result.effect,
                    "baseline_restored": result.baseline_restored},
        )


def run_ablation(runtime: NeuralRuntime, tokens: list[int], *, hook_point: str, layer: int,
                  token_pos: int, kind: str, replacement: list[float] | None = None,
                  strength: float = 1.0) -> InterventionResult:
    """One ablation at one site, plus the before/after/restored triple needed to show the effect
    is real and that nothing about the runtime's own state changed."""
    baseline = runtime.forward_with_hooks(tokens, ()).output
    iv = Intervention(hook_point, layer, token_pos, kind, replacement, strength=strength)
    intervened = runtime.forward_with_intervention(tokens, (), (iv,)).output
    restored = runtime.forward_with_hooks(tokens, ()).output
    effect = [a - b for a, b in zip(intervened, baseline)]
    return InterventionResult(baseline, intervened, restored, effect)


def intervention_effect_ci(runtime: NeuralRuntime, tokens: list[int], *, hook_point: str,
                            layer: int, token_pos: int, kind: str, rng: random.Random,
                            replacement: list[float] | None = None, strength: float = 1.0,
                            n_boot: int = 20,
                            noise_fn: Callable[[list[float] | None, random.Random],
                                                list[float] | None] | None = None,
                            ) -> tuple[float, float]:
    """checklist 4.4: 'record ... uncertainty.' Mirrors provenance.attribution's
    bootstrap_effect_ci: with no noise_fn, the reference backend's forward pass is
    deterministic, so there is nothing to resample over and this returns a degenerate point
    interval; `noise_fn` lets a caller perturb the replacement across trials (e.g. jitter a
    mean-ablation replacement by measurement noise) to get a real percentile interval on
    effect_magnitude."""
    if noise_fn is None:
        result = run_ablation(runtime, tokens, hook_point=hook_point, layer=layer,
                               token_pos=token_pos, kind=kind, replacement=replacement,
                               strength=strength)
        return (result.effect_magnitude, result.effect_magnitude)
    magnitudes = []
    for _ in range(n_boot):
        perturbed = noise_fn(replacement, rng)
        result = run_ablation(runtime, tokens, hook_point=hook_point, layer=layer,
                               token_pos=token_pos, kind=kind, replacement=perturbed,
                               strength=strength)
        magnitudes.append(result.effect_magnitude)
    magnitudes.sort()
    lo = magnitudes[int(0.025 * len(magnitudes))]
    hi = magnitudes[int(0.975 * len(magnitudes)) - 1]
    return (lo, max(lo, hi))


def mean_ablation_replacement(traces: list[ExecutionTrace], *, hook_point: str,
                               layer: int) -> list[float]:
    """checklist 4.4: 'mean ... ablation.' The replacement value is each neuron's own empirical
    mean across already-captured traces (profiling/stats.py's neuron_stats) -- 'ablate to the
    population mean' is a real statistic computed from real traces, not a guessed constant. The
    'matched-input' and 'resampling' ablation kinds this same checklist bullet names are already
    covered by run_activation_patch(), which patches in a real captured activation from a
    token-aligned donor context -- what this function adds is the one kind that genuinely
    needed something run_activation_patch doesn't compute: a population statistic."""
    stats_by_neuron = {s.neuron: s.mean for s in neuron_stats(traces, hook_point=hook_point, layer=layer)}
    if not stats_by_neuron:
        raise ValueError(
            f"no activations found for (hook_point={hook_point!r}, layer={layer}) in the "
            "given traces -- mean ablation needs at least one real sample per neuron"
        )
    width = max(stats_by_neuron) + 1
    return [stats_by_neuron.get(i, 0.0) for i in range(width)]


def dose_response(runtime: NeuralRuntime, tokens: list[int], *, hook_point: str, layer: int,
                   token_pos: int, kind: str, strengths: tuple[float, ...],
                   replacement: list[float] | None = None) -> list[tuple[float, float]]:
    """checklist 4.4, NMO-072: 'intervention strength and dose-response.' Returns
    (strength, effect_magnitude) pairs; strength=0.0 is always a no-op (checked by the caller
    of this module via test), so the curve has a real zero point, not an extrapolated one."""
    return [(s, run_ablation(runtime, tokens, hook_point=hook_point, layer=layer,
                              token_pos=token_pos, kind=kind, replacement=replacement,
                              strength=s).effect_magnitude)
            for s in strengths]


@dataclass
class JointInterventionResult:
    joint: InterventionResult
    individual: dict[str, InterventionResult]  # keyed by a label the caller chooses

    @property
    def interaction(self) -> float:
        """checklist 4.4, NMO-072: 'joint interventions and interaction estimates.' I = effect of
        both together minus the sum of each alone; I != 0 means the sites' effects are not
        independent (synergistic if I > 0 in the same direction, interfering if I < 0)."""
        return self.joint.effect_magnitude - sum(r.effect_magnitude for r in self.individual.values())


def run_joint_ablation(runtime: NeuralRuntime, tokens: list[int], *,
                        sites: dict[str, tuple[str, int, int, str]]) -> JointInterventionResult:
    """checklist 4.4, NMO-072: 'joint interventions.' `sites` maps a label to
    (hook_point, layer, token_pos, kind); every site is ablated in the same forward pass, and
    each is also ablated alone, so `.interaction` is computable."""
    baseline = runtime.forward_with_hooks(tokens, ()).output
    ivs = tuple(Intervention(hp, layer, pos, kind) for hp, layer, pos, kind in sites.values())
    intervened = runtime.forward_with_intervention(tokens, (), ivs).output
    restored = runtime.forward_with_hooks(tokens, ()).output
    joint = InterventionResult(baseline, intervened, restored,
                                [a - b for a, b in zip(intervened, baseline)])
    individual = {
        label: run_ablation(runtime, tokens, hook_point=hp, layer=layer, token_pos=pos, kind=kind)
        for label, (hp, layer, pos, kind) in sites.items()
    }
    return JointInterventionResult(joint, individual)


def sufficiency_test(component_result: InterventionResult, *, full_removal: InterventionResult,
                      threshold: float = 0.0) -> bool:
    """checklist 4.4: 'test ... sufficiency under explicitly stated assumptions.' Assumption:
    a component is sufficient to explain the fully-ablated effect if ablating it alone already
    accounts for at least as much of the output change as removing everything does (within
    `threshold`) -- i.e. the rest contributes no more than this one component already does."""
    return component_result.effect_magnitude >= full_removal.effect_magnitude - threshold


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
