import tempfile
import unittest
from pathlib import Path

from eval.dataset import EvalCase, load_dataset
from eval.runner import EvalRunner


def _fake_retriever_factory(ranking_by_query):
    def retrieve(case):
        return ranking_by_query.get(case.query, [])

    return retrieve


class DatasetTests(unittest.TestCase):
    def test_load_dataset_skips_comments_and_validates(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "g.jsonl"
            p.write_text(
                "# a comment\n"
                '{"id": "c1", "query": "total?", "relevant_doc_ids": ["d1"]}\n'
                "\n"
                '{"query": "terms?", "expected_facts": ["net 30"]}\n',
                encoding="utf-8",
            )
            cases = load_dataset(p)
        self.assertEqual(len(cases), 2)
        self.assertEqual(cases[0].id, "c1")
        # second case gets an auto-derived id from filename:lineno
        self.assertTrue(cases[1].id.endswith(":4"))

    def test_case_without_ground_truth_raises(self):
        with self.assertRaises(ValueError):
            EvalCase(id="bad", query="hi")

    def test_case_with_empty_query_raises(self):
        with self.assertRaises(ValueError):
            EvalCase(id="bad", query="  ", relevant_doc_ids=("d1",))


class RunnerTests(unittest.TestCase):
    def test_runner_aggregates_doc_granularity(self):
        cases = [
            EvalCase(id="q1", query="a", relevant_doc_ids=("d1",), tags=("invoice",)),
            EvalCase(id="q2", query="b", relevant_doc_ids=("d9",), tags=("invoice",)),
        ]
        ranking = {
            "a": [{"chunk_id": "c1", "doc_id": "d1"}],  # hit
            "b": [{"chunk_id": "c2", "doc_id": "d2"}],  # miss
        }
        runner = EvalRunner(_fake_retriever_factory(ranking), k_values=(1, 3))
        report = runner.run(cases)

        self.assertEqual(report.aggregate["recall@1"], 0.5)
        self.assertEqual(report.aggregate["hit@1"], 0.5)
        self.assertEqual(report.n_errors, 0)
        self.assertIn("invoice", report.by_tag)
        self.assertEqual(report.cases[0].granularity, "doc")

    def test_runner_scores_answers_when_answerer_present(self):
        cases = [EvalCase(id="q1", query="a", relevant_doc_ids=("d1",), expected_facts=("1200",))]
        retrieve = _fake_retriever_factory({"a": [{"chunk_id": "c1", "doc_id": "d1"}]})

        def answerer(case):
            return {"answer": "The total is 1200.", "citations": [{"doc_id": "d1"}]}

        report = EvalRunner(retrieve, answerer, k_values=(1,)).run(cases)
        self.assertEqual(report.aggregate["fact_coverage"], 1.0)
        self.assertEqual(report.aggregate["citation_precision"], 1.0)

    def test_runner_survives_retriever_exception(self):
        cases = [EvalCase(id="q1", query="boom", relevant_doc_ids=("d1",))]

        def boom(case):
            raise RuntimeError("qdrant down")

        report = EvalRunner(boom).run(cases)
        self.assertEqual(report.n_errors, 1)
        self.assertEqual(report.cases[0].error, "qdrant down")


if __name__ == "__main__":
    unittest.main()
