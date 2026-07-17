import unittest

from services.enrichment import (
    InvoiceEnricher,
    default_enrichers,
    is_numeric_query,
    parse_date_range,
)


class FakeDB:
    def __init__(self, between=None, by_number=None, total=0.0):
        self._between = between or []
        self._by_number = by_number or []
        self._total = total
        self.calls = []

    def find_invoice_doc_ids_between(self, *, start, end):
        self.calls.append(("between", start, end))
        return list(self._between)

    def find_invoice_doc_ids_by_number_like(self, token):
        self.calls.append(("by_number", token))
        return list(self._by_number)

    def total_spend(self, *, start, end):
        self.calls.append(("total", start, end))
        return self._total


class DateRangeTests(unittest.TestCase):
    def test_quarter_and_fy(self):
        self.assertEqual(parse_date_range("spend in Q4 2024"), ("2024-10-01", "2024-12-31"))
        self.assertEqual(parse_date_range("Q1 FY2025 numbers"), ("2025-04-01", "2025-06-30"))

    def test_no_range_returns_none(self):
        self.assertIsNone(parse_date_range("what are the termination terms"))

    def test_is_numeric_query(self):
        self.assertTrue(is_numeric_query("grand total due"))
        self.assertFalse(is_numeric_query("who signed the contract"))


class InvoiceEnricherRefineTests(unittest.TestCase):
    def setUp(self):
        self.enricher = InvoiceEnricher()

    def test_date_range_constrains_docs_and_biases_tables_when_numeric(self):
        db = FakeDB(between=["d1", "d2"])
        ref = self.enricher.refine(
            "total amount in Q4 2024", doc_ids=[], types_any=[], filters={}, db=db, numeric=True
        )
        self.assertEqual(set(ref.doc_ids), {"d1", "d2"})
        self.assertIn("table", ref.types_any)
        self.assertEqual(ref.date_range, ("2024-10-01", "2024-12-31"))

    def test_date_range_intersects_existing_doc_filter(self):
        db = FakeDB(between=["d1", "d2", "d3"])
        ref = self.enricher.refine(
            "amounts in Q4 2024", doc_ids=["d2", "d9"], types_any=[], filters={}, db=db, numeric=False
        )
        self.assertEqual(set(ref.doc_ids), {"d2"})  # intersection only
        self.assertNotIn("table", ref.types_any)  # not numeric -> no table bias

    def test_invoice_id_constrains_docs(self):
        db = FakeDB(by_number=["dX"])
        ref = self.enricher.refine(
            "details for INV-2024-001", doc_ids=[], types_any=[], filters={}, db=db, numeric=False
        )
        self.assertEqual(ref.doc_ids, ["dX"])
        self.assertIn(("by_number", "INV-2024-001"), db.calls)

    def test_date_last_days_filter(self):
        db = FakeDB(between=["dA"])
        ref = self.enricher.refine(
            "recent invoices", doc_ids=[], types_any=[], filters={"date_last_days": 90}, db=db, numeric=False
        )
        self.assertEqual(ref.doc_ids, ["dA"])

    def test_db_failure_is_swallowed(self):
        class Boom(FakeDB):
            def find_invoice_doc_ids_between(self, *, start, end):
                raise RuntimeError("db down")

        ref = self.enricher.refine(
            "Q4 2024 totals", doc_ids=["keep"], types_any=[], filters={}, db=Boom(), numeric=True
        )
        # date range still parsed; doc filter untouched by the failed lookup
        self.assertEqual(ref.doc_ids, ["keep"])
        self.assertEqual(ref.date_range, ("2024-10-01", "2024-12-31"))


class InvoiceEnricherSynthTests(unittest.TestCase):
    def test_total_spend_synthetic_hit(self):
        db = FakeDB(total=4200.5)
        hits = InvoiceEnricher().synthesize_hits("total spend in Q4 2024", db=db)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["doc_id"], "structured:invoices")
        self.assertIn("4200.50", hits[0]["text"])
        self.assertEqual(hits[0]["score"], 0.99)

    def test_no_synth_without_total_intent(self):
        self.assertEqual(InvoiceEnricher().synthesize_hits("who signed it", db=FakeDB()), [])

    def test_no_synth_without_date_range(self):
        self.assertEqual(InvoiceEnricher().synthesize_hits("total spend overall", db=FakeDB()), [])


class RegistryTests(unittest.TestCase):
    def test_default_enrichers(self):
        names = [e.name for e in default_enrichers()]
        self.assertEqual(names, ["invoice"])


if __name__ == "__main__":
    unittest.main()
