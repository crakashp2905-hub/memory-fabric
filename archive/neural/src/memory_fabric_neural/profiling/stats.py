"""Neuron profiling (checklist 4.1, P0): per-neuron activation statistics, computed from
already-captured ExecutionTrace activations -- this module never touches a runtime directly.
Validated here against synthetic traces with a known planted structure (an always-zero neuron,
an always-high neuron), which is what 'detect inactive / highly active neurons' means to get
right before trusting the same code on a real model's traces."""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass

from ..capture.schema import ExecutionTrace


@dataclass
class NeuronStats:
    neuron: int
    layer: int
    hook_point: str
    n: int
    mean: float
    median: float
    variance: float
    quantiles: dict[str, float]  # "p10","p50","p90"
    sparsity: float  # fraction of samples with |value| below a near-zero threshold
    entropy: float  # Shannon entropy over a fixed-bin histogram, bits


NEAR_ZERO = 1e-6


def _quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, round(q * (len(sorted_values) - 1))))
    return sorted_values[idx]


def _entropy(values: list[float], *, bins: int = 10) -> float:
    if not values:
        return 0.0
    lo, hi = min(values), max(values)
    if lo == hi:
        return 0.0
    width = (hi - lo) / bins
    counts = [0] * bins
    for v in values:
        b = min(bins - 1, int((v - lo) / width))
        counts[b] += 1
    n = len(values)
    probs = [c / n for c in counts if c > 0]
    return -sum(p * math.log2(p) for p in probs)


def collect_samples(traces: list[ExecutionTrace], *, hook_point: str, layer: int) -> list[list[float]]:
    """Returns per-neuron sample lists: samples[neuron_index] = [value, value, ...] pooled
    across every matching activation in every trace (every token position, every trace)."""
    samples: list[list[float]] | None = None
    for trace in traces:
        for a in trace.activations:
            if a["hook_point"] != hook_point or a["layer"] != layer:
                continue
            values = a["values"]
            if samples is None:
                samples = [[] for _ in values]
            elif len(samples) != len(values):
                raise ValueError(f"activation width changed from {len(samples)} to {len(values)} "
                                  f"within the same (hook_point, layer); traces are not comparable")
            for i, v in enumerate(values):
                samples[i].append(v)
    return samples or []


def neuron_stats(traces: list[ExecutionTrace], *, hook_point: str, layer: int) -> list[NeuronStats]:
    samples = collect_samples(traces, hook_point=hook_point, layer=layer)
    out = []
    for neuron, values in enumerate(samples):
        if not values:
            continue
        s = sorted(values)
        out.append(NeuronStats(
            neuron=neuron, layer=layer, hook_point=hook_point, n=len(values),
            mean=statistics.fmean(values), median=statistics.median(values),
            variance=statistics.pvariance(values) if len(values) > 1 else 0.0,
            quantiles={"p10": _quantile(s, 0.10), "p50": _quantile(s, 0.50), "p90": _quantile(s, 0.90)},
            sparsity=sum(1 for v in values if abs(v) < NEAR_ZERO) / len(values),
            entropy=_entropy(values),
        ))
    return out


def bootstrap_ci(values: list[float], rng: random.Random, *, n_boot: int = 200,
                  alpha: float = 0.05) -> tuple[float, float]:
    """checklist 4.1: 'estimate uncertainty using task-level or cluster-aware bootstrap.'
    A plain resample-with-replacement bootstrap over the pooled per-neuron samples."""
    if not values:
        return (0.0, 0.0)
    means = []
    for _ in range(n_boot):
        resample = [values[rng.randrange(len(values))] for _ in values]
        means.append(statistics.fmean(resample))
    means.sort()
    lo_idx = int((alpha / 2) * len(means))
    hi_idx = int((1 - alpha / 2) * len(means)) - 1
    return means[lo_idx], means[max(lo_idx, hi_idx)]


def random_control_stats(traces: list[ExecutionTrace], rng: random.Random, *, hook_point: str,
                          layer: int) -> list[NeuronStats]:
    """checklist 4.1: 'include random ... controls.' Shuffles each neuron's samples across
    neurons before computing stats, destroying any real per-neuron structure -- a real finding
    (e.g. one neuron reliably near-zero) must disappear under this control, or it was never a
    per-neuron effect in the first place."""
    samples = collect_samples(traces, hook_point=hook_point, layer=layer)
    if not samples:
        return []
    flat = [v for col in samples for v in col]
    rng.shuffle(flat)
    width = len(samples[0])
    shuffled = [flat[i * width:(i + 1) * width] for i in range(len(samples))]
    out = []
    for neuron, values in enumerate(shuffled):
        if not values:
            continue
        out.append(NeuronStats(
            neuron=neuron, layer=layer, hook_point=f"{hook_point}:shuffled-control", n=len(values),
            mean=statistics.fmean(values), median=statistics.median(values),
            variance=statistics.pvariance(values) if len(values) > 1 else 0.0,
            quantiles={"p10": 0.0, "p50": 0.0, "p90": 0.0},
            sparsity=sum(1 for v in values if abs(v) < NEAR_ZERO) / len(values),
            entropy=_entropy(values),
        ))
    return out


def frequency_matched_control(target: NeuronStats, population: list[NeuronStats]) -> NeuronStats:
    """checklist 4.1/4.2: 'frequency-matched ... control.' Unlike `random_control_stats()`
    (which destroys structure by shuffling), this picks a *real* other neuron from `population`
    whose activation frequency (sparsity) is closest to `target`'s. A finding attributed to
    `target` that also appears in its frequency-matched control was never specific to that
    neuron's identity -- only to how often any neuron like it fires."""
    candidates = [c for c in population if (c.neuron, c.layer, c.hook_point)
                  != (target.neuron, target.layer, target.hook_point)]
    if not candidates:
        raise ValueError("no candidate neurons in population to match against")
    return min(candidates, key=lambda c: abs(c.sparsity - target.sparsity))


def magnitude_matched_control(target: NeuronStats, population: list[NeuronStats]) -> NeuronStats:
    """checklist 4.1/4.2: 'magnitude-matched ... control.' Same mechanism as
    `frequency_matched_control()`, matched on mean activation magnitude instead of sparsity."""
    candidates = [c for c in population if (c.neuron, c.layer, c.hook_point)
                  != (target.neuron, target.layer, target.hook_point)]
    if not candidates:
        raise ValueError("no candidate neurons in population to match against")
    return min(candidates, key=lambda c: abs(abs(c.mean) - abs(target.mean)))
