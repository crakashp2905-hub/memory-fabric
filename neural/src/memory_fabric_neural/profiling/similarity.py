"""Neuron clustering and similarity search (checklist 4.1, NMO-051): 'implement clustering,
similarity search, normalized cross-layer comparisons and repeated-session/agent comparisons.'
No external clustering library -- correlation-threshold grouping and cosine similarity are both
exact and simple enough to implement and test directly, matching this repository's
zero-dependency-core convention carried into the neural package's own pure-stdlib backend."""

from __future__ import annotations

import math

from .conditional import pearson_correlation


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError("cosine similarity needs equal-length vectors")
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def nearest_neurons(query: list[float], candidates: dict[int, list[float]], *,
                     k: int = 5) -> list[tuple[int, float]]:
    """checklist 4.1: 'similarity search.' Returns up to k (neuron_id, cosine_similarity)
    pairs, most similar first."""
    scored = [(neuron, cosine_similarity(query, vec)) for neuron, vec in candidates.items()]
    return sorted(scored, key=lambda item: item[1], reverse=True)[:k]


def cluster_by_correlation(samples: dict[int, list[float]], *,
                            threshold: float = 0.8) -> list[set[int]]:
    """checklist 4.1: 'clustering.' Greedy correlation-threshold clustering: two neurons join
    the same cluster iff their Pearson correlation exceeds `threshold`; transitively connected
    neurons merge into one cluster. Deterministic given a fixed iteration order (neuron ids
    sorted ascending), so the same input always produces the same clustering."""
    neurons = sorted(samples)
    parent = {n: n for n in neurons}

    def find(n: int) -> int:
        while parent[n] != n:
            n = parent[n]
        return n

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i, a in enumerate(neurons):
        for b in neurons[i + 1:]:
            if len(samples[a]) < 2:
                continue
            if abs(pearson_correlation(samples[a], samples[b])) >= threshold:
                union(a, b)

    clusters: dict[int, set[int]] = {}
    for n in neurons:
        clusters.setdefault(find(n), set()).add(n)
    return list(clusters.values())


def normalize_cross_layer(samples: list[float]) -> list[float]:
    """checklist 4.1: 'normalized cross-layer comparisons.' Z-score normalization so activation
    scales from different layers (which can differ by orders of magnitude) become comparable.
    Returns all zeros for a constant vector rather than dividing by zero."""
    if not samples:
        return []
    mean = sum(samples) / len(samples)
    variance = sum((v - mean) ** 2 for v in samples) / len(samples)
    std = math.sqrt(variance)
    if std == 0:
        return [0.0] * len(samples)
    return [(v - mean) / std for v in samples]
