from __future__ import annotations

import math
import re
from typing import List, Optional


def _estimated_tokens(text: str) -> int:
    return max(1, math.ceil(len(text or "") / 4))


def _extract_cite_nums(s: str) -> List[int]:
    try:
        nums = [int(m.group(1)) for m in re.finditer(r"\[\^?(\d+)\]", s or "")]
        out = []
        for n in nums:
            if n not in out:
                out.append(n)
        return out
    except Exception:
        return []


def _token_set(s: str) -> set:
    toks = re.split(r"[^A-Za-z0-9]+", (s or "").lower())
    return {t for t in toks if len(t) >= 3}


def _numbers_in(s: str) -> List[str]:
    return re.findall(r"\b\d+(?:[\.,]\d+)?\b", s or "")


def _groundedness(answer: str, context: str) -> float:
    try:
        ats = _token_set(answer)
        cts = _token_set(context)
        if not ats:
            return 0.0
        inter = len(ats.intersection(cts))
        base = inter / max(1, len(ats))
        anum = set(_numbers_in(answer))
        cnum = set(_numbers_in(context))
        num_score = (len(anum.intersection(cnum)) / max(1, len(anum))) if anum else base
        return round(0.4 * base + 0.6 * num_score, 3)
    except Exception:
        return 0.0


def _intent(q: str) -> str:
    s = (q or "").lower()
    if re.search(r"\b(total|amount|sum|grand total|balance due)\b", s):
        return "NUMERIC_TOTAL"
    if re.search(r"\b(list|show|summarize|summarise|items|line items)\b", s):
        return "LIST"
    if re.search(r"\b(payment terms|termination|limitation of liability|governing law|confidentiality|clause)\b", s):
        return "CLAUSE"
    return "DEFAULT"


_money_rx = re.compile(
    r"(?<!\w)(?:₹|rs\.?\s*|usd\s*\$|\$)?\s*([0-9]{1,3}(?:[,\s][0-9]{2,3})*(?:\.[0-9]{1,2})|[0-9]+(?:\.[0-9]{1,2})?)",
    re.I,
)


_TOTAL_LINE_RX = re.compile(
    r"(?:^|\n)[^\n]*?\b(?:grand\s*total|total\s*amount|balance\s*due|amount\s*due|total)\b"
    r"[^\n0-9]{0,40}([0-9]{1,3}(?:[,\s][0-9]{2,3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)",
    re.I,
)


def _try_sum_from_context(context: str) -> Optional[float]:
    """Extract an explicitly-labelled total from the retrieved context.

    The previous implementation summed every currency-looking number it saw,
    which conflated line items, subtotals, taxes, and grand totals into one
    fictional figure. We now only return a value when the context contains a
    line that *names* a total (e.g. "Grand total: 1,234.56") and we extract
    exactly that number — no arithmetic, no inference.
    """
    if not context:
        return None
    matches = []
    for m in _TOTAL_LINE_RX.finditer(context):
        raw = m.group(1).replace(",", "").replace(" ", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        if val > 0:
            matches.append(val)
    if not matches:
        return None
    # If the document repeats the same total (e.g. summary + footer), prefer it.
    # If labelled totals disagree, refuse to guess and let the model answer.
    unique = {round(v, 2) for v in matches}
    if len(unique) == 1:
        return round(matches[0], 2)
    return None
