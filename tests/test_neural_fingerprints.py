"""NMO Phase III P1 (checklist 5.3): neural fingerprints -- normalization/versioning,
similarity, collision-rate estimation, staleness, and stability under perturbation."""

from __future__ import annotations

import random
import unittest

from memory_fabric_neural.provenance.fingerprints import (
    SCHEMA_VERSION,
    CollisionEstimate,
    estimate_collision_rate,
    is_stale,
    make_fingerprint,
    similarity,
    measure_stability,
    sweep_stale_fingerprints,
)


class FingerprintConstruction(unittest.TestCase):
    def test_an_unknown_kind_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            make_fingerprint([1.0, 2.0], kind="not-a-real-kind", model_digest="d")

    def test_the_vector_is_l2_normalized(self) -> None:
        fp = make_fingerprint([3.0, 4.0], kind="activation", model_digest="d")
        norm = sum(v * v for v in fp.vector) ** 0.5
        self.assertAlmostEqual(norm, 1.0)

    def test_a_zero_vector_does_not_crash(self) -> None:
        fp = make_fingerprint([0.0, 0.0], kind="activation", model_digest="d")
        self.assertEqual(fp.vector, (0.0, 0.0))

    def test_identical_input_gives_identical_digest(self) -> None:
        a = make_fingerprint([1.0, 2.0, 3.0], kind="feature", model_digest="d")
        b = make_fingerprint([1.0, 2.0, 3.0], kind="feature", model_digest="d")
        self.assertEqual(a.digest, b.digest)

    def test_schema_version_is_recorded(self) -> None:
        fp = make_fingerprint([1.0], kind="memory", model_digest="d")
        self.assertEqual(fp.schema_version, SCHEMA_VERSION)


class Similarity(unittest.TestCase):
    def test_identical_vectors_are_maximally_similar(self) -> None:
        a = make_fingerprint([1.0, 2.0, 3.0], kind="circuit", model_digest="d")
        b = make_fingerprint([1.0, 2.0, 3.0], kind="circuit", model_digest="d")
        self.assertAlmostEqual(similarity(a, b), 1.0)

    def test_orthogonal_vectors_have_zero_similarity(self) -> None:
        a = make_fingerprint([1.0, 0.0], kind="decision", model_digest="d")
        b = make_fingerprint([0.0, 1.0], kind="decision", model_digest="d")
        self.assertAlmostEqual(similarity(a, b), 0.0)


class Staleness(unittest.TestCase):
    def test_a_fingerprint_from_a_different_model_is_stale(self) -> None:
        fp = make_fingerprint([1.0], kind="activation", model_digest="model-a")
        self.assertTrue(is_stale(fp, current_model_digest="model-b"))

    def test_a_fingerprint_from_the_current_model_is_not_stale(self) -> None:
        fp = make_fingerprint([1.0], kind="activation", model_digest="model-a")
        self.assertFalse(is_stale(fp, current_model_digest="model-a"))


class CollisionRate(unittest.TestCase):
    def test_distinct_well_separated_fingerprints_have_zero_false_match_rate(self) -> None:
        fingerprints = [
            ("identity-a", make_fingerprint([1.0, 0.0, 0.0], kind="memory", model_digest="d")),
            ("identity-b", make_fingerprint([0.0, 1.0, 0.0], kind="memory", model_digest="d")),
            ("identity-c", make_fingerprint([0.0, 0.0, 1.0], kind="memory", model_digest="d")),
        ]
        estimate = estimate_collision_rate(fingerprints, similarity_threshold=0.9)
        self.assertEqual(estimate.false_match_rate, 0.0)

    def test_near_identical_fingerprints_under_different_identities_are_false_matches(self) -> None:
        fingerprints = [
            ("identity-a", make_fingerprint([1.0, 0.0001], kind="memory", model_digest="d")),
            ("identity-b", make_fingerprint([1.0, 0.0002], kind="memory", model_digest="d")),
        ]
        estimate = estimate_collision_rate(fingerprints, similarity_threshold=0.9)
        self.assertEqual(estimate.false_match_rate, 1.0)

    def test_no_cross_identity_pairs_gives_a_defined_zero_rate(self) -> None:
        fingerprints = [("same", make_fingerprint([1.0], kind="memory", model_digest="d"))]
        estimate = estimate_collision_rate(fingerprints)
        self.assertEqual(estimate, CollisionEstimate(0.0, 0))


class Stability(unittest.TestCase):
    def test_zero_perturbation_gives_perfect_stability(self) -> None:
        score = measure_stability([1.0, 2.0, 3.0], kind="activation", model_digest="d",
                                perturbation=0.0, rng=random.Random(0))
        self.assertAlmostEqual(score, 1.0)

    def test_stability_decreases_as_perturbation_grows(self) -> None:
        small = measure_stability([1.0, 2.0, 3.0], kind="activation", model_digest="d",
                                perturbation=0.01, rng=random.Random(0))
        large = measure_stability([1.0, 2.0, 3.0], kind="activation", model_digest="d",
                                perturbation=5.0, rng=random.Random(0))
        self.assertGreaterEqual(small, large)


class ModelVersionChangeInvalidation(unittest.TestCase):
    """checklist 11.2's 'model version changes' failure row (NMO-256): sweep_stale_fingerprints()
    is the automatic invalidation trigger -- a caller swapping the current model does not check
    each fingerprint one at a time."""

    def test_sweep_returns_only_fingerprints_from_a_different_model(self) -> None:
        current = [make_fingerprint([1.0], kind="activation", model_digest="model-current")
                   for _ in range(3)]
        stale = [make_fingerprint([2.0], kind="activation", model_digest="model-old")
                  for _ in range(2)]
        swept = sweep_stale_fingerprints(current + stale, current_model_digest="model-current")
        self.assertEqual(len(swept), 2)
        self.assertTrue(all(fp.model_digest == "model-old" for fp in swept))

    def test_sweep_returns_nothing_when_no_model_change_occurred(self) -> None:
        fps = [make_fingerprint([1.0], kind="memory", model_digest="model-a") for _ in range(4)]
        self.assertEqual(sweep_stale_fingerprints(fps, current_model_digest="model-a"), [])


if __name__ == "__main__":
    unittest.main()
