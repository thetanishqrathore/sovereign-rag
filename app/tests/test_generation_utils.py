import unittest

from services.generation_utils import _extract_cite_nums, _groundedness, _intent


class GenerationUtilsTests(unittest.TestCase):
    def test_extract_cite_nums_supports_bracket_and_caret_forms(self):
        text = "Answer cites [1], [^2], [1], and ignores [abc]."
        self.assertEqual(_extract_cite_nums(text), [1, 2])

    def test_intent_classifies_common_query_shapes(self):
        self.assertEqual(_intent("What is the grand total?"), "NUMERIC_TOTAL")
        self.assertEqual(_intent("List the line items"), "LIST")
        self.assertEqual(_intent("Show payment terms"), "LIST")

    def test_groundedness_rewards_context_overlap_and_numbers(self):
        high = _groundedness("Total due is 1200", "Invoice says total due is 1200")
        low = _groundedness("Termination is immediate", "Invoice says total due is 1200")
        self.assertGreater(high, low)


if __name__ == "__main__":
    unittest.main()
