"""Pure ranking / answer-quality metrics.

Everything here is a free function over plain Python data so it can be unit
tested without a database, Qdrant, or an LLM. ``retrieved`` is always an
ordered sequence of ids (best first); ``relevant`` is the unordered set of
ids that *should* have been retrieved.
"""

from __future__ import annotations

import math
import re
from typing import Iterable, Sequence


def _dedupe_keep_order(ids: Iterable[str]) -> list[str]:
    """Drop duplicate ids while preserving first-seen order."""
    seen: set[str] = set()
    out: list[str] = []
    for i in ids:
        if i in seen:
            continue
        seen.add(i)
        out.append(i)
    return out


def recall_at_k(retrieved: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """Fraction of relevant ids present in the top-``k`` retrieved ids."""
    rel = set(relevant)
    if not rel:
        return 0.0
    topk = set(_dedupe_keep_order(retrieved)[:k])
    return len(topk & rel) / len(rel)


def precision_at_k(retrieved: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """Fraction of the top-``k`` retrieved ids that are relevant."""
    if k <= 0:
        return 0.0
    rel = set(relevant)
    topk = _dedupe_keep_order(retrieved)[:k]
    if not topk:
        return 0.0
    return sum(1 for i in topk if i in rel) / len(topk)


def hit_at_k(retrieved: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """1.0 if any relevant id appears in the top-``k``, else 0.0."""
    rel = set(relevant)
    topk = _dedupe_keep_order(retrieved)[:k]
    return 1.0 if any(i in rel for i in topk) else 0.0


def mrr(retrieved: Sequence[str], relevant: Iterable[str]) -> float:
    """Reciprocal rank of the first relevant id (0.0 if none retrieved)."""
    rel = set(relevant)
    for idx, i in enumerate(_dedupe_keep_order(retrieved), start=1):
        if i in rel:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(retrieved: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """Binary-gain nDCG@k.

    Gains are 1 for relevant ids and 0 otherwise; the ideal ranking places
    ``min(k, |relevant|)`` relevant ids first. Returns 0.0 when there are no
    relevant ids.
    """
    rel = set(relevant)
    if not rel:
        return 0.0
    topk = _dedupe_keep_order(retrieved)[:k]
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, i in enumerate(topk, start=1)
        if i in rel
    )
    ideal_hits = min(k, len(rel))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return (dcg / idcg) if idcg else 0.0


def citation_precision(cited_doc_ids: Iterable[str], relevant_doc_ids: Iterable[str]) -> float:
    """Fraction of cited documents that are actually relevant.

    Returns 1.0 when nothing was cited *and* nothing was expected (vacuously
    correct), 0.0 when something was cited but nothing was expected.
    """
    cited = _dedupe_keep_order(cited_doc_ids)
    rel = set(relevant_doc_ids)
    if not cited:
        return 1.0 if not rel else 0.0
    return sum(1 for d in cited if d in rel) / len(cited)


def citation_recall(cited_doc_ids: Iterable[str], relevant_doc_ids: Iterable[str]) -> float:
    """Fraction of relevant documents that were cited."""
    rel = set(relevant_doc_ids)
    if not rel:
        return 1.0
    cited = set(cited_doc_ids)
    return len(cited & rel) / len(rel)


_WS = re.compile(r"\s+")


def _normalize_text(s: str) -> str:
    """Lowercase, strip thousands separators, and collapse whitespace.

    This lets numeric facts like ``1,200.00`` match ``1200.00`` in the answer.
    """
    s = (s or "").lower()
    s = s.replace(",", "")
    return _WS.sub(" ", s).strip()


def fact_coverage(answer: str, expected_facts: Iterable[str]) -> float:
    """Fraction of expected fact strings present (normalized) in the answer.

    Returns 1.0 when no facts are expected.
    """
    facts = [f for f in expected_facts if str(f).strip()]
    if not facts:
        return 1.0
    hay = _normalize_text(answer)
    hits = sum(1 for f in facts if _normalize_text(str(f)) in hay)
    return hits / len(facts)
