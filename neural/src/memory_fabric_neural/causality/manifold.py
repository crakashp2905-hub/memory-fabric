"""Off-manifold / distribution-shift detection (checklist 4.4, NMO-075: 'detect off-manifold
effects, distribution shift and collateral degradation'). Flags an intervention whose
replacement values fall far outside the activation distribution that profiling.stats already
measured for that site -- a replacement that is itself implausible for the model to produce
naturally, independent of whether it changed the output."""

from __future__ import annotations

from dataclasses import dataclass

from ..profiling.stats import NeuronStats


@dataclass(frozen=True)
class ManifoldVerdict:
    neuron: int
    value: float
    z_score: float
    off_manifold: bool


def z_scores(values: list[float], stats_by_neuron: dict[int, NeuronStats], *,
             threshold: float = 3.0) -> list[ManifoldVerdict]:
    """One verdict per value, using the matching neuron's recorded mean/variance as the
    reference distribution. A neuron with zero recorded variance (e.g. an always-zero neuron)
    treats any nonzero value as maximally off-manifold rather than dividing by zero."""
    verdicts = []
    for neuron, value in enumerate(values):
        stats = stats_by_neuron.get(neuron)
        if stats is None:
            verdicts.append(ManifoldVerdict(neuron, value, float("inf"), True))
            continue
        std = stats.variance ** 0.5
        z = float("inf") if std == 0 and value != stats.mean else (
            0.0 if std == 0 else abs(value - stats.mean) / std
        )
        verdicts.append(ManifoldVerdict(neuron, value, z, z > threshold))
    return verdicts


def collateral_degradation(unrelated_effect_magnitude: float, *,
                            baseline_noise_floor: float) -> bool:
    """checklist 4.4: '... collateral degradation.' An intervention meant to target one site
    collaterally degrades unrelated behaviour if its effect on an unrelated probe exceeds the
    noise floor measured with no intervention at all (a caller-supplied baseline, e.g. the
    effect magnitude of re-running the same unintervened forward pass twice)."""
    return unrelated_effect_magnitude > baseline_noise_floor
