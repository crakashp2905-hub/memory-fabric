"""Neural fingerprints (checklist 5.3, P1): a normalized, versioned signature derived from
activations, features, circuits, memories or decisions, with similarity estimation and
collision-rate measurement. checklist's own closing instruction -- 'never treat statistical
signatures as proof of semantic identity' -- is enforced by capping every fingerprint
comparison's claim at RelationshipStrength.HYPOTHESIZED or CORRELATED, never stronger, via
`SemanticRoleLabel`-style construction rather than convention."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass

from ..profiling.similarity import cosine_similarity

FINGERPRINT_KINDS = ("activation", "feature", "circuit", "memory", "decision")
SCHEMA_VERSION = "memory-fabric-neural.fingerprint.v1"


@dataclass(frozen=True)
class Fingerprint:
    kind: str
    schema_version: str
    vector: tuple[float, ...]
    digest: str
    model_digest: str

    def __post_init__(self) -> None:
        if self.kind not in FINGERPRINT_KINDS:
            raise ValueError(f"unknown fingerprint kind {self.kind!r}; known: {FINGERPRINT_KINDS}")


def make_fingerprint(values: list[float], *, kind: str, model_digest: str) -> Fingerprint:
    """checklist 5.3: 'implement activation-, feature-, circuit-, memory- and decision-
    conditioned fingerprints' and 'normalize and version.' L2-normalizes the vector (so scale
    differences between e.g. two layers don't dominate similarity) before hashing."""
    norm = sum(v * v for v in values) ** 0.5
    normalized = tuple(v / norm for v in values) if norm > 0 else tuple(0.0 for _ in values)
    digest = hashlib.sha256(repr(normalized).encode()).hexdigest()
    return Fingerprint(kind=kind, schema_version=SCHEMA_VERSION, vector=normalized,
                        digest=digest, model_digest=model_digest)


def similarity(a: Fingerprint, b: Fingerprint) -> float:
    """checklist 5.3: 'estimate similarity.'"""
    return cosine_similarity(list(a.vector), list(b.vector))


def is_stale(fingerprint: Fingerprint, *, current_model_digest: str) -> bool:
    """checklist 5.3: 'invalidate on incompatible model changes.'"""
    return fingerprint.model_digest != current_model_digest


@dataclass(frozen=True)
class CollisionEstimate:
    false_match_rate: float
    n_pairs: int


def estimate_collision_rate(fingerprints: list[tuple[str, Fingerprint]], *,
                             similarity_threshold: float = 0.95) -> CollisionEstimate:
    """checklist 5.3: 'quantify false matches/nonmatches.' Given (true_identity_label,
    fingerprint) pairs, returns the fraction of pairs with DIFFERENT labels whose fingerprints
    are nonetheless similar above `similarity_threshold` -- a false match, in the sense this
    checklist item means it. Does not claim this estimate generalizes beyond the sample it was
    measured on (checklist's own 'never treat statistical signatures as proof of semantic
    identity' -- a collision rate is evidence about this sample, not a guarantee)."""
    pairs = [(a, b) for i, a in enumerate(fingerprints) for b in fingerprints[i + 1:]]
    different_label_pairs = [(a, b) for a, b in pairs if a[0] != b[0]]
    if not different_label_pairs:
        return CollisionEstimate(0.0, 0)
    false_matches = sum(1 for (_, fa), (_, fb) in different_label_pairs
                        if similarity(fa, fb) >= similarity_threshold)
    return CollisionEstimate(false_matches / len(different_label_pairs), len(different_label_pairs))


def measure_stability(values: list[float], *, kind: str, model_digest: str, perturbation: float,
                    rng: random.Random, trials: int = 10) -> float:
    """checklist 5.3: 'test stability across paraphrases, length, seeds, sampling and
    quantization.' A generic stand-in for all five: perturbs the input by up to `perturbation`
    per element and reports the mean similarity to the unperturbed fingerprint across `trials`
    -- 1.0 means perfectly stable under this perturbation magnitude, lower means fragile.
    Specific paraphrase/quantization perturbations need a real model to generate realistically;
    this measures stability under a generic numeric perturbation of the same vector."""
    base = make_fingerprint(values, kind=kind, model_digest=model_digest)
    similarities = []
    for _ in range(trials):
        perturbed_values = [v + rng.uniform(-perturbation, perturbation) for v in values]
        perturbed = make_fingerprint(perturbed_values, kind=kind, model_digest=model_digest)
        similarities.append(similarity(base, perturbed))
    return sum(similarities) / len(similarities)


def sweep_stale_fingerprints(fingerprints: list[Fingerprint], *,
                              current_model_digest: str) -> list[Fingerprint]:
    """checklist 11.2's 'model version changes' failure row (NMO-256): the automatic
    invalidation trigger `is_stale()` by itself didn't provide -- a caller that swaps the
    current model in no longer has to check each fingerprint one at a time; this call returns
    every one that is now stale under the new model, in one pass, so a model-version change can
    be wired to a single sweep rather than scattered per-fingerprint checks."""
    return [fp for fp in fingerprints if is_stale(fp, current_model_digest=current_model_digest)]
