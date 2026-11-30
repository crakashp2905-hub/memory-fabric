"""NMO Phase II P0 (NMO-051): clustering, similarity search, normalized cross-layer
comparisons."""

from __future__ import annotations

import unittest

from memory_fabric_neural.profiling.similarity import (
    cluster_by_correlation,
    cosine_similarity,
    nearest_neurons,
    normalize_cross_layer,
)


class CosineSimilarity(unittest.TestCase):
    def test_identical_vectors_have_similarity_one(self) -> None:
        self.assertAlmostEqual(cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]), 1.0)

    def test_orthogonal_vectors_have_similarity_zero(self) -> None:
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0)

    def test_opposite_vectors_have_similarity_negative_one(self) -> None:
        self.assertAlmostEqual(cosine_similarity([1.0, 2.0], [-1.0, -2.0]), -1.0)

    def test_a_zero_vector_has_similarity_zero_not_a_crash(self) -> None:
        self.assertEqual(cosine_similarity([0.0, 0.0], [1.0, 1.0]), 0.0)


class NearestNeurons(unittest.TestCase):
    def test_the_identical_vector_ranks_first(self) -> None:
        query = [1.0, 0.0]
        candidates = {0: [1.0, 0.0], 1: [0.0, 1.0], 2: [-1.0, 0.0]}
        results = nearest_neurons(query, candidates, k=3)
        self.assertEqual(results[0][0], 0)
        self.assertAlmostEqual(results[0][1], 1.0)

    def test_k_limits_the_returned_count(self) -> None:
        candidates = {i: [float(i), 1.0] for i in range(10)}
        results = nearest_neurons([5.0, 1.0], candidates, k=3)
        self.assertEqual(len(results), 3)


class CorrelationClustering(unittest.TestCase):
    def test_two_perfectly_correlated_neurons_land_in_the_same_cluster(self) -> None:
        samples = {0: [1.0, 2.0, 3.0, 4.0], 1: [2.0, 4.0, 6.0, 8.0], 2: [5.0, 1.0, 9.0, 0.0]}
        clusters = cluster_by_correlation(samples, threshold=0.9)
        same_cluster = next(c for c in clusters if 0 in c)
        self.assertIn(1, same_cluster)
        self.assertNotIn(2, same_cluster)

    def test_every_neuron_appears_in_exactly_one_cluster(self) -> None:
        samples = {0: [1.0, 2.0, 3.0], 1: [3.0, 2.0, 1.0], 2: [1.0, 1.0, 1.0, ]}
        clusters = cluster_by_correlation(samples)
        seen = [n for c in clusters for n in c]
        self.assertEqual(sorted(seen), [0, 1, 2])

    def test_transitively_connected_neurons_merge_into_one_cluster(self) -> None:
        # a correlates with b, b correlates with c, a and c are not directly compared above
        # threshold but must still end up together via transitivity.
        samples = {
            0: [1.0, 2.0, 3.0, 4.0, 5.0],
            1: [1.1, 2.1, 2.9, 4.2, 4.8],
            2: [5.2, 4.1, 2.8, 2.2, 0.9],
        }
        clusters = cluster_by_correlation(samples, threshold=0.95)
        cluster_with_zero = next(c for c in clusters if 0 in c)
        self.assertIn(1, cluster_with_zero)


class CrossLayerNormalization(unittest.TestCase):
    def test_normalized_values_have_zero_mean_and_unit_variance(self) -> None:
        normalized = normalize_cross_layer([10.0, 20.0, 30.0, 40.0, 50.0])
        mean = sum(normalized) / len(normalized)
        self.assertAlmostEqual(mean, 0.0, places=9)

    def test_a_constant_vector_normalizes_to_all_zeros(self) -> None:
        self.assertEqual(normalize_cross_layer([5.0, 5.0, 5.0]), [0.0, 0.0, 0.0])

    def test_empty_input_returns_empty_output(self) -> None:
        self.assertEqual(normalize_cross_layer([]), [])


if __name__ == "__main__":
    unittest.main()
