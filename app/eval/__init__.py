"""RAG evaluation harness.

Pure, infra-free metric functions (``metrics``) plus a dataset loader
(``dataset``) and an :class:`~eval.runner.EvalRunner` that drives any
retrieval / answer callable and aggregates scores. The CLI in ``eval.cli``
wires the runner to the live ``RetrievalService`` / ``GenerationService``.
"""

from __future__ import annotations

from eval.dataset import EvalCase, load_dataset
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
from eval.runner import CaseScore, EvalReport, EvalRunner

__all__ = [
    "EvalCase",
    "load_dataset",
    "recall_at_k",
    "precision_at_k",
    "hit_at_k",
    "mrr",
    "ndcg_at_k",
    "citation_precision",
    "citation_recall",
    "fact_coverage",
    "EvalRunner",
    "EvalReport",
    "CaseScore",
]
