"""Conditional neuron statistics (checklist 4.1, NMO-049): 'calculate conditional activation,
selectivity, co-activation, correlation and mutual information on controlled labels.'
`stats.py`'s `collect_samples` already pools activations by (hook_point, layer); this module
adds the condition-label dimension on top, and is validated against synthetic traces with a
planted condition-dependent neuron before trusting it on a real model's labeled task set."""

from __future__ import annotations

import math
import statistics

from ..capture.schema import ExecutionTrace
from .stats import collect_samples


def collect_samples_by_condition(traces_by_condition: dict[str, list[ExecutionTrace]], *,
                                  hook_point: str, layer: int) -> dict[str, list[list[float]]]:
    """Returns {condition: samples[neuron_index] = [values...]}, same shape as
    stats.collect_samples but keyed by condition label first."""
    return {
        condition: collect_samples(traces, hook_point=hook_point, layer=layer)
        for condition, traces in traces_by_condition.items()
    }


def conditional_means(samples_by_condition: dict[str, list[list[float]]]) -> dict[str, list[float]]:
    """checklist 4.1: 'conditional activation.' Per-condition, per-neuron mean."""
    return {
        condition: [statistics.fmean(neuron_samples) if neuron_samples else 0.0
                    for neuron_samples in samples]
        for condition, samples in samples_by_condition.items()
    }


def selectivity(means_by_condition: dict[str, list[float]], neuron: int) -> float:
    """checklist 4.1: 'selectivity.' A common neuroscience formula: (best - second_best) /
    (best + second_best) over the per-condition means for one neuron, in [-1, 1]. 1.0 means
    the neuron responds to exactly one condition and nothing else; 0.0 means its two strongest
    conditions drive it equally (no selective preference)."""
    values = sorted((means[neuron] for means in means_by_condition.values()), reverse=True)
    if len(values) < 2:
        return 1.0 if values and values[0] != 0 else 0.0
    best, second = values[0], values[1]
    denom = abs(best) + abs(second)
    return (best - second) / denom if denom else 0.0


def detect_task_sensitive_neurons(means_by_condition: dict[str, list[float]], *,
                                   threshold: float = 0.5) -> list[int]:
    """checklist 4.1 (NMO-050): 'detect task-sensitive, context-sensitive neurons.' A neuron is
    flagged when its selectivity across conditions (task labels, context labels -- whatever the
    caller's `means_by_condition` keys mean) meets or exceeds `threshold`: its activation
    depends on which condition produced it, not just noise. Conditions are caller-labeled
    (checklist's own 'controlled labels'); this says nothing about *which* task or context a
    neuron responds to, only that it responds differently to different ones."""
    n_neurons = len(next(iter(means_by_condition.values())))
    return [i for i in range(n_neurons) if selectivity(means_by_condition, i) >= threshold]


def detect_candidate_polysemantic_neurons(means_by_condition: dict[str, list[float]], *,
                                           dominance_ratio: float = 0.5,
                                           min_active_conditions: int = 2) -> list[int]:
    """checklist 4.1 (NMO-050): 'candidate polysemantic neurons.' A conservative, purely
    structural flag, deliberately independent of `selectivity()` (which measures top-1-vs-top-2
    *preference* and is highest for a single-condition specialist, the opposite of what this
    asks) -- a neuron is a *candidate* when at least `min_active_conditions` conditions each
    drive it to within `dominance_ratio` of its own strongest response, meaning several
    distinct conditions light the neuron up comparably rather than one dominant feature. This
    is a candidate signal for further investigation only, never a semantic claim about what the
    neuron represents -- that needs qualitative review this module cannot do."""
    n_neurons = len(next(iter(means_by_condition.values())))
    candidates = []
    for neuron in range(n_neurons):
        magnitudes = [abs(means[neuron]) for means in means_by_condition.values()]
        peak = max(magnitudes)
        if peak == 0:
            continue
        active = sum(1 for m in magnitudes if m >= dominance_ratio * peak)
        if active >= min_active_conditions:
            candidates.append(neuron)
    return candidates


def pearson_correlation(a: list[float], b: list[float]) -> float:
    """checklist 4.1: 'co-activation, correlation.' Pearson's r between two neurons' sample
    vectors across the same pool of traces; 0.0 when either is constant (undefined correlation,
    not a crash)."""
    if len(a) != len(b) or len(a) < 2:
        raise ValueError("correlation needs two equal-length vectors of at least 2 samples")
    mean_a, mean_b = statistics.fmean(a), statistics.fmean(b)
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
    var_a = sum((x - mean_a) ** 2 for x in a)
    var_b = sum((y - mean_b) ** 2 for y in b)
    denom = (var_a * var_b) ** 0.5
    return cov / denom if denom else 0.0


def mutual_information(a: list[float], b: list[float], *, bins: int = 5) -> float:
    """checklist 4.1: 'mutual information.' A histogram-based MI estimate in bits between two
    neurons' sample vectors, binned into equal-width buckets each. Zero for two neurons with no
    joint structure above what the discretization itself introduces; exact zero only in the
    idealized case, so this is an estimate, not a hypothesis test."""
    if len(a) != len(b) or not a:
        raise ValueError("mutual information needs two equal-length nonempty vectors")

    def _bin_index(v: float, lo: float, hi: float) -> int:
        if hi == lo:
            return 0
        return min(bins - 1, int((v - lo) / (hi - lo) * bins))

    lo_a, hi_a = min(a), max(a)
    lo_b, hi_b = min(b), max(b)
    joint_counts: dict[tuple[int, int], int] = {}
    a_counts: dict[int, int] = {}
    b_counts: dict[int, int] = {}
    n = len(a)
    for x, y in zip(a, b):
        bx, by = _bin_index(x, lo_a, hi_a), _bin_index(y, lo_b, hi_b)
        joint_counts[(bx, by)] = joint_counts.get((bx, by), 0) + 1
        a_counts[bx] = a_counts.get(bx, 0) + 1
        b_counts[by] = b_counts.get(by, 0) + 1

    mi = 0.0
    for (bx, by), count in joint_counts.items():
        p_xy = count / n
        p_x = a_counts[bx] / n
        p_y = b_counts[by] / n
        mi += p_xy * math.log2(p_xy / (p_x * p_y))
    return mi
