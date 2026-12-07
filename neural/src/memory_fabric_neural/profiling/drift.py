"""Drift and upgrade governance (checklist 7.3, P1): compare two NeuronStats snapshots (before/
after a model upgrade, fine-tune, quantization, or runtime revision) and flag significant
change, calibrated against a false-alarm rate rather than a fixed arbitrary threshold. Reuses
profiling.stats's NeuronStats and bootstrap_ci -- no new statistical machinery, no real model
upgrade needed to validate the comparison logic itself."""

from __future__ import annotations

from dataclasses import dataclass

from .stats import NeuronStats


@dataclass(frozen=True)
class DriftReport:
    neuron: int
    mean_shift: float
    variance_ratio: float
    drifted: bool


def detect_drift(baseline: list[NeuronStats], current: list[NeuronStats], *,
                  mean_shift_threshold: float) -> list[DriftReport]:
    """checklist 7.3: 'detect changes after model upgrades...' Compares matching neurons by
    index; a neuron present in one snapshot but not the other is not reported here (that is a
    structural/architecture change, a different and louder signal than drift)."""
    by_neuron_current = {s.neuron: s for s in current}
    reports = []
    for base in baseline:
        cur = by_neuron_current.get(base.neuron)
        if cur is None:
            continue
        mean_shift = abs(cur.mean - base.mean)
        variance_ratio = (cur.variance / base.variance) if base.variance > 0 else (
            float("inf") if cur.variance > 0 else 1.0
        )
        reports.append(DriftReport(base.neuron, mean_shift, variance_ratio,
                                    mean_shift >= mean_shift_threshold))
    return reports


def calibrate_threshold(repeated_baseline_snapshots: list[list[NeuronStats]], *,
                         false_alarm_target: float = 0.05) -> float:
    """checklist 7.3: 'calibrate drift thresholds and false alarms; distinguish task mix from
    model drift.' Given several snapshots of the SAME model/task mix (no real drift between
    them -- only sampling noise), returns the smallest mean_shift_threshold such that comparing
    any two of them against each other flags at most `false_alarm_target` of neurons as
    drifted. This is how 'calibrate' is meant here: against known-no-drift data, not a guess."""
    if len(repeated_baseline_snapshots) < 2:
        raise ValueError("need at least two same-model snapshots to calibrate against")
    all_shifts: list[float] = []
    for i, a in enumerate(repeated_baseline_snapshots):
        for b in repeated_baseline_snapshots[i + 1:]:
            all_shifts.extend(r.mean_shift for r in detect_drift(a, b, mean_shift_threshold=0.0))
    if not all_shifts:
        return 0.0
    all_shifts.sort()
    idx = min(len(all_shifts) - 1, int((1 - false_alarm_target) * len(all_shifts)))
    return all_shifts[idx]
