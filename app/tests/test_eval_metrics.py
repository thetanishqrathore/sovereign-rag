import unittest

from eval.metrics import (
    citation_precision,
    citation_recall,
    fact_coverage,
    hit_at_k,
    mrr,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)


class RetrievalMetricsTests(unittest.TestCase):
    def setUp(self):
        # relevant = {a, c}; b/d/e are distractors
        self.retrieved = ["a", "b", "c", "d", "e"]
        self.relevant = ["a", "c"]

    def test_recall_at_k_accumulates_with_depth(self):
        self.assertEqual(recall_at_k(self.retrieved, self.relevant, 1), 0.5)
        self.assertEqual(recall_at_k(self.retrieved, self.relevant, 3), 1.0)

    def test_recall_with_no_relevant_is_zero(self):
        self.assertEqual(recall_at_k(self.retrieved, [], 5), 0.0)

    def test_precision_at_k(self):
        self.assertEqual(precision_at_k(self.retrieved, self.relevant, 2), 0.5)
        self.assertEqual(precision_at_k(self.retrieved, self.relevant, 0), 0.0)

    def test_hit_at_k_is_binary(self):
        self.assertEqual(hit_at_k(self.retrieved, self.relevant, 1), 1.0)
        self.assertEqual(hit_at_k(["x", "y"], self.relevant, 2), 0.0)

    def test_mrr_uses_first_relevant_rank(self):
        self.assertEqual(mrr(self.retrieved, self.relevant), 1.0)  # 'a' at rank 1
        self.assertEqual(mrr(["b", "a", "c"], self.relevant), 0.5)  # 'a' at rank 2
        self.assertEqual(mrr(["x", "y"], self.relevant), 0.0)

    def test_ndcg_perfect_ranking_is_one(self):
        self.assertAlmostEqual(ndcg_at_k(["a", "c", "b"], self.relevant, 3), 1.0)

    def test_ndcg_rewards_higher_placement(self):
        good = ndcg_at_k(["a", "b", "c"], self.relevant, 3)
        worse = ndcg_at_k(["b", "d", "a"], self.relevant, 3)
        self.assertGreater(good, worse)
        self.assertTrue(0.0 < worse < 1.0)

    def test_duplicates_do_not_inflate_recall(self):
        self.assertEqual(recall_at_k(["a", "a", "a"], self.relevant, 3), 0.5)


class AnswerMetricsTests(unittest.TestCase):
    def test_citation_precision_and_recall(self):
        self.assertEqual(citation_precision(["d1", "d2"], ["d1"]), 0.5)
        self.assertEqual(citation_recall(["d1"], ["d1", "d2"]), 0.5)

    def test_citation_precision_vacuous_cases(self):
        self.assertEqual(citation_precision([], []), 1.0)
        self.assertEqual(citation_precision(["d1"], []), 0.0)

    def test_fact_coverage_normalizes_numbers(self):
        self.assertEqual(fact_coverage("The total due is 1,200.00 dollars", ["1200.00"]), 1.0)
        self.assertEqual(fact_coverage("Nothing here", ["1200.00", "tax"]), 0.0)
        self.assertEqual(fact_coverage("anything", []), 1.0)

    def test_fact_coverage_partial(self):
        self.assertAlmostEqual(
            fact_coverage("total 1200 and net terms", ["1200", "missing"]), 0.5
        )


if __name__ == "__main__":
    unittest.main()
