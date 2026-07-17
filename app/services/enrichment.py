"""Pluggable, domain-specific query enrichment.

The core retrieval/generation engines are domain-agnostic. Invoice/finance
heuristics — natural-language date ranges, invoice-id matching, "total spend"
synthesis — live here behind the :class:`DomainEnricher` protocol so they can
be swapped, extended, or removed per deployment without touching the hot path.

Two phases:
  * ``refine``           — pre-retrieval: narrow doc/type filters from the query.
  * ``synthesize_hits``  — pre-generation: inject structured facts as synthetic
                            hits the LLM can ground on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

_NUMERIC_HINT = re.compile(
    r"\b(total|amount|due|sum|balance|qty|quantity|price|fee|fees|tax|subtotal|grand\s*total)\b",
    re.I,
)
_INVOICE_ID = re.compile(r"\b([A-Z]{2,6}[-_/]?[0-9]{2,4}[-_/]?[0-9]{1,6})\b")
_MONTHS = {
    m.lower(): i
    for i, m in enumerate(
        [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ],
        start=1,
    )
}


def parse_date_range(q: str) -> Optional[tuple[str, str]]:
    """Parse simple natural-language ranges like 'last quarter', 'Q4 2024',
    'last month', 'last year'. Returns (start_iso, end_iso) inclusive, or None.
    """
    s = (q or "").lower()
    today = datetime.utcnow().date()
    m = re.search(r"last\s+(\d{1,3})\s*(day|days|week|weeks|month|months)", s)
    if m:
        n = int(m.group(1)); unit = m.group(2)
        if 'day' in unit:
            start = today - timedelta(days=n)
        elif 'week' in unit:
            start = today - timedelta(weeks=n)
        else:
            start = today - timedelta(days=30 * n)  # months approx 30 days
        return start.isoformat(), today.isoformat()
    if "last month" in s:
        first_this = today.replace(day=1)
        last_month_end = first_this - timedelta(days=1)
        last_month_start = last_month_end.replace(day=1)
        return last_month_start.isoformat(), last_month_end.isoformat()
    if "last year" in s:
        y = today.year - 1
        return f"{y}-01-01", f"{y}-12-31"

    def quarter_bounds(year: int, qn: int):
        if qn == 1: return f"{year}-01-01", f"{year}-03-31"
        if qn == 2: return f"{year}-04-01", f"{year}-06-30"
        if qn == 3: return f"{year}-07-01", f"{year}-09-30"
        return f"{year}-10-01", f"{year}-12-31"

    qn = ((today.month - 1) // 3) + 1
    if "this quarter" in s:
        return quarter_bounds(today.year, qn)
    if "last quarter" in s:
        y, ql = (today.year, qn - 1)
        if ql == 0:
            y -= 1; ql = 4
        return quarter_bounds(y, ql)
    m = re.search(r"\bq([1-4])\s*(20\d{2})\b", s)
    if m:
        qnum = int(m.group(1)); year = int(m.group(2))
        return quarter_bounds(year, qnum)
    # FYQ like Q1 FY2025 or Q1 FY25 (financial year starting April)
    m = re.search(r"\bq([1-4])\s*fy\s*(20?\d{2})\b", s)
    if m:
        qnum = int(m.group(1)); y = m.group(2)
        year = int(y if len(y) == 4 else ("20" + y))
        fyq = {1: (4, 6), 2: (7, 9), 3: (10, 12), 4: (1, 3)}
        m1, m2 = fyq[qnum]
        yy1 = year if qnum != 4 else (year + 1)
        yy2 = year if qnum != 4 else (year + 1)
        start = datetime(yy1, m1, 1).date()
        if m2 == 12:
            end = datetime(yy2, 12, 31).date()
        else:
            end = (datetime(yy2, m2 + 1, 1).date() - timedelta(days=1))
        return start.isoformat(), end.isoformat()
    # Month YYYY like 'January 2024'
    for name, mnum in _MONTHS.items():
        if name in s:
            m2 = re.search(name + r"\s+(20\d{2})", s)
            if m2:
                y = int(m2.group(1))
                start = datetime(y, mnum, 1).date()
                if mnum == 12:
                    end = datetime(y, 12, 31).date()
                else:
                    end = (datetime(y, mnum + 1, 1).date() - timedelta(days=1))
                return start.isoformat(), end.isoformat()
    return None


def is_numeric_query(q: str) -> bool:
    """True if the query mentions a numeric/financial quantity."""
    return bool(_NUMERIC_HINT.search(q or ""))


@dataclass
class RetrievalRefinement:
    """Result of pre-retrieval filter narrowing."""

    doc_ids: List[str] = field(default_factory=list)
    types_any: List[str] = field(default_factory=list)
    date_range: Optional[tuple[str, str]] = None


@runtime_checkable
class DomainEnricher(Protocol):
    """A pluggable domain adapter. Implementations must be side-effect-free
    aside from the read-only DB lookups they perform.
    """

    name: str

    def refine(
        self,
        q: str,
        *,
        doc_ids: List[str],
        types_any: List[str],
        filters: Dict[str, Any],
        db: Any,
        numeric: bool,
    ) -> RetrievalRefinement: ...

    def synthesize_hits(self, q: str, *, db: Any) -> List[Dict[str, Any]]: ...


class InvoiceEnricher:
    """Invoice/finance domain heuristics extracted from the retrieval/generation
    hot paths. Behaviour is unchanged from the original inline logic.
    """

    name = "invoice"

    def refine(
        self,
        q: str,
        *,
        doc_ids: List[str],
        types_any: List[str],
        filters: Dict[str, Any],
        db: Any,
        numeric: bool,
    ) -> RetrievalRefinement:
        doc_ids = list(doc_ids)
        types_any = list(types_any)

        # Natural-language date range -> constrain to invoice docs in that range.
        try:
            dr = parse_date_range(q)
        except Exception:
            dr = None
        if dr:
            start, end = dr
            try:
                inv = db.find_invoice_doc_ids_between(start=start, end=end)
            except Exception:
                inv = []
            if inv:
                doc_ids = list(set(doc_ids).intersection(inv)) if doc_ids else list(inv)
            if numeric and "table" not in types_any:
                types_any.append("table")  # bias toward table chunks

        # Invoice ID pattern (e.g., INV-2024-001) to constrain docs.
        try:
            m = _INVOICE_ID.search(q or "")
            if m:
                tok = m.group(1)
                try:
                    ids = db.find_invoice_doc_ids_by_number_like(tok)
                except Exception:
                    ids = []
                if ids:
                    doc_ids = list(set(doc_ids).intersection(ids) if doc_ids else ids)
        except Exception:
            pass

        # Optional explicit "last N days" filter from the UI.
        try:
            days = int(filters.get("date_last_days")) if isinstance(filters.get("date_last_days"), int) else None
        except Exception:
            days = None
        if days and days > 0:
            try:
                today = datetime.utcnow().date()
                start = (today - timedelta(days=days)).isoformat()
                end = today.isoformat()
                inv = db.find_invoice_doc_ids_between(start=start, end=end)
                if inv:
                    doc_ids = list(set(doc_ids).intersection(inv) if doc_ids else inv)
            except Exception:
                pass

        return RetrievalRefinement(doc_ids=doc_ids, types_any=types_any, date_range=dr)

    def synthesize_hits(self, q: str, *, db: Any) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            s = (q or "").lower()
            wants_total = any(
                k in s for k in ["total spend", "spend", "amount due", "total amount", "sum of invoices"]
            ) or ("invoice" in s and any(k in s for k in ["total", "amount"]))
            dr = parse_date_range(q)
            if wants_total and dr:
                start, end = dr
                try:
                    tot = db.total_spend(start=start, end=end)
                    out.append(
                        {
                            "chunk_id": f"structured:invoices:{start}:{end}",
                            "doc_id": "structured:invoices",
                            "uri": f"db://invoices?start={start}&end={end}",
                            "text": f"Structured metric: total_spend from {start} to {end} = {tot:.2f}",
                            "meta": {"types": ["metric", "table"]},
                            "page_start": 1,
                            "page_end": 1,
                            "score": 0.99,
                        }
                    )
                except Exception:
                    pass
        except Exception:
            pass
        return out


def default_enrichers() -> List[DomainEnricher]:
    """The enrichers active by default. Swap/extend per deployment."""
    return [InvoiceEnricher()]
