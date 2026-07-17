"""Drive a retrieval / answer callable over a golden set and aggregate scores.

The runner is deliberately decoupled from the live services: it takes plain
callables, so the same harness works in unit tests (with fake retrievers) and
in the CLI (wired to ``RetrievalService``). Retrieval is scored at chunk
granularity when the case provides ``relevant_chunk_ids``, otherwise at
document granularity.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from statistics import mean
from typing import Any, Callable, Mapping, Sequence

from eval.dataset import EvalCase
from eval.metrics import (
    citation_precision,
    citation_recall,
    fact_coverage,
    hit_at_k,
    mrr,
    ndcg_at_k,
    recall_at_k,
)

# A retriever maps a case to an ordered list of hit dicts (best first). Each hit
# is expected to carry ``chunk_id`` and ``doc_id`` keys.
Retriever = Callable[[EvalCase], Sequence[Mapping[str, Any]]]
# An answerer maps a case to an answer payload: {"answer": str, "citations": [...]}.
Answerer = Callable[[EvalCase], Mapping[str, Any]]


@dataclass
class CaseScore:
    """Per-case metric values plus the granularity used and wall-clock time."""

    case_id: str
    granularity: str  # "chunk" | "doc"
    metrics: dict[str, float] = field(default_factory=dict)
    latency_ms: float = 0.0
    tags: tuple[str, ...] = ()
    error: str | None = None


@dataclass
class EvalReport:
    """Aggregate report over an entire golden set."""

    k_values: tuple[int, ...]
    cases: list[CaseScore] = field(default_factory=list)
    aggregate: dict[str, float] = field(default_factory=dict)
    by_tag: dict[str, dict[str, float]] = field(default_factory=dict)
    n_errors: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "k_values": list(self.k_values),
            "n_cases": len(self.cases),
            "n_errors": self.n_errors,
            "aggregate": self.aggregate,
            "by_tag": self.by_tag,
            "cases": [
                {
                    "case_id": c.case_id,
                    "granularity": c.granularity,
                    "latency_ms": round(c.latency_ms, 1),
                    "tags": list(c.tags),
                    "error": c.error,
                    "metrics": {k: round(v, 4) for k, v in c.metrics.items()},
                }
                for c in self.cases
            ],
        }

    def render_table(self) -> str:
        """Render the aggregate metrics as a fixed-width text table."""
        lines = [
            f"RAG eval  —  {len(self.cases)} cases, {self.n_errors} errors",
            "-" * 44,
        ]
        for name, val in sorted(self.aggregate.items()):
            lines.append(f"{name:<28}{val:>10.4f}")
        if self.by_tag:
            lines.append("")
            lines.append("By tag (recall@5 / faithfulness):")
            for tag, m in sorted(self.by_tag.items()):
                r5 = m.get("recall@5", float("nan"))
                ff = m.get("fact_coverage", float("nan"))
                lines.append(f"  {tag:<22}{r5:>8.3f}{ff:>10.3f}")
        return "\n".join(lines)


def _retrieval_metrics(
    case: EvalCase, hits: Sequence[Mapping[str, Any]], k_values: Sequence[int]
) -> tuple[str, dict[str, float]]:
    """Compute recall/ndcg/hit@k + MRR at chunk or doc granularity."""
    if case.relevant_chunk_ids:
        granularity = "chunk"
        relevant = case.relevant_chunk_ids
        retrieved = [str(h.get("chunk_id")) for h in hits]
    else:
        granularity = "doc"
        relevant = case.relevant_doc_ids
        retrieved = [str(h.get("doc_id")) for h in hits]

    metrics: dict[str, float] = {"mrr": mrr(retrieved, relevant)}
    for k in k_values:
        metrics[f"recall@{k}"] = recall_at_k(retrieved, relevant, k)
        metrics[f"ndcg@{k}"] = ndcg_at_k(retrieved, relevant, k)
        metrics[f"hit@{k}"] = hit_at_k(retrieved, relevant, k)
    return granularity, metrics


def _answer_metrics(case: EvalCase, payload: Mapping[str, Any]) -> dict[str, float]:
    """Compute fact coverage + citation precision/recall for an answer."""
    answer = str(payload.get("answer") or "")
    citations = payload.get("citations") or []
    cited_doc_ids = [str(c.get("doc_id")) for c in citations if c.get("doc_id")]
    return {
        "fact_coverage": fact_coverage(answer, case.expected_facts),
        "citation_precision": citation_precision(cited_doc_ids, case.relevant_doc_ids),
        "citation_recall": citation_recall(cited_doc_ids, case.relevant_doc_ids),
    }


class EvalRunner:
    """Run retrieval (and optionally answering) over a golden set."""

    def __init__(
        self,
        retriever: Retriever,
        answerer: Answerer | None = None,
        *,
        k_values: Sequence[int] = (1, 3, 5, 10),
    ):
        self.retriever = retriever
        self.answerer = answerer
        self.k_values = tuple(sorted(set(int(k) for k in k_values)))

    def run(self, dataset: Sequence[EvalCase]) -> EvalReport:
        report = EvalReport(k_values=self.k_values)
        for case in dataset:
            report.cases.append(self._run_case(case))
        report.n_errors = sum(1 for c in report.cases if c.error)
        self._aggregate(report)
        return report

    def _run_case(self, case: EvalCase) -> CaseScore:
        t0 = time.time()
        try:
            hits = list(self.retriever(case))
            granularity, metrics = _retrieval_metrics(case, hits, self.k_values)
            if self.answerer is not None:
                metrics.update(_answer_metrics(case, self.answerer(case)))
            return CaseScore(
                case_id=case.id,
                granularity=granularity,
                metrics=metrics,
                latency_ms=(time.time() - t0) * 1000.0,
                tags=case.tags,
            )
        except Exception as exc:  # noqa: BLE001 - eval must survive a bad case
            return CaseScore(
                case_id=case.id,
                granularity="error",
                latency_ms=(time.time() - t0) * 1000.0,
                tags=case.tags,
                error=str(exc),
            )

    def _aggregate(self, report: EvalReport) -> None:
        scored = [c for c in report.cases if c.error is None]
        if not scored:
            return

        metric_names = sorted({name for c in scored for name in c.metrics})
        for name in metric_names:
            vals = [c.metrics[name] for c in scored if name in c.metrics]
            if vals:
                report.aggregate[name] = mean(vals)
        report.aggregate["latency_ms_mean"] = mean(c.latency_ms for c in scored)

        tags = {t for c in scored for t in c.tags}
        for tag in tags:
            tagged = [c for c in scored if tag in c.tags]
            agg: dict[str, float] = {}
            for name in metric_names:
                vals = [c.metrics[name] for c in tagged if name in c.metrics]
                if vals:
                    agg[name] = mean(vals)
            report.by_tag[tag] = agg
