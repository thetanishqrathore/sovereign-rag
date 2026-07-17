import unittest
from unittest.mock import MagicMock

try:
    from services.retrieval import RetrievalService

    _IMPORT_ERROR = None
except Exception as exc:  # e.g. psycopg not installed outside the container
    RetrievalService = None  # type: ignore
    _IMPORT_ERROR = exc


class FakeDB:
    """Records the single batched neighbor call and returns canned neighbors."""

    def __init__(self, neighbors):
        self._neighbors = neighbors
        self.calls = []

    def fetch_neighbor_chunks_batch(self, targets):
        self.calls.append(list(targets))
        return {key: self._neighbors.get(key, {"prev": None, "next": None}) for key in targets}


def _make_service(db):
    # Bypass __init__ (which builds optional reranker/HyDE providers) — we only
    # exercise the pure stitching method here.
    svc = RetrievalService.__new__(RetrievalService)
    svc.db = db
    svc.log = MagicMock()
    return svc


@unittest.skipIf(RetrievalService is None, f"retrieval deps unavailable: {_IMPORT_ERROR}")
class WindowExpansionTests(unittest.TestCase):
    def test_stitches_prev_and_next_in_single_batch_call(self):
        db = FakeDB(
            {
                ("doc1", 10): {
                    "prev": {"chunk_id": "p", "text": "PREV", "span_start": 5, "span_end": 9},
                    "next": {"chunk_id": "n", "text": "NEXT", "span_start": 11, "span_end": 15},
                }
            }
        )
        svc = _make_service(db)
        hits = [{"doc_id": "doc1", "chunk_id": "c", "text": "MID", "span_start": 10, "span_end": 10}]

        out = svc._expand_context_window(hits)

        self.assertEqual(out[0]["text"], "PREV\n\nMID\n\nNEXT")
        self.assertEqual(out[0]["span_start"], 5)  # expanded to prev start
        self.assertEqual(out[0]["span_end"], 15)  # expanded to next end
        self.assertTrue(out[0]["window_expanded"])
        # Exactly one batched DB round-trip regardless of hit count
        self.assertEqual(len(db.calls), 1)

    def test_no_neighbors_leaves_hit_untouched(self):
        db = FakeDB({})
        svc = _make_service(db)
        hits = [{"doc_id": "doc1", "chunk_id": "c", "text": "ONLY", "span_start": 3, "span_end": 3}]

        out = svc._expand_context_window(hits)

        self.assertEqual(out[0]["text"], "ONLY")
        self.assertNotIn("window_expanded", out[0])

    def test_only_top_five_are_windowed(self):
        db = FakeDB({})
        svc = _make_service(db)
        hits = [
            {"doc_id": "d", "chunk_id": str(i), "text": "t", "span_start": i, "span_end": i}
            for i in range(8)
        ]

        svc._expand_context_window(hits)

        # batched call should contain only the first five targets
        self.assertEqual(len(db.calls[0]), 5)

    def test_survives_db_failure(self):
        db = MagicMock()
        db.fetch_neighbor_chunks_batch.side_effect = RuntimeError("db down")
        svc = _make_service(db)
        hits = [{"doc_id": "d", "chunk_id": "c", "text": "keep", "span_start": 1, "span_end": 1}]

        out = svc._expand_context_window(hits)

        self.assertEqual(out[0]["text"], "keep")


if __name__ == "__main__":
    unittest.main()
