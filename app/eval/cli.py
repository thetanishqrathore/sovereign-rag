"""Command-line entry point for the RAG evaluation harness.

Wires :class:`~eval.runner.EvalRunner` to the live ``RetrievalService`` /
``GenerationService`` built by ``bootstrap.create_services`` and runs a golden
set against them.

Usage (from the repo root, with the stack reachable)::

    PYTHONPATH=app python -m eval.cli --dataset app/eval/golden/sample.jsonl
    PYTHONPATH=app python -m eval.cli --dataset <set>.jsonl --answer --json report.json

``--answer`` additionally runs generation (slower, needs an LLM) so faithfulness
and citation metrics are reported. Without it only retrieval metrics run.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from eval.dataset import EvalCase, load_dataset
from eval.runner import EvalRunner


def _build_retriever(retrieval_service, default_k: int):
    def retrieve(case: EvalCase) -> Sequence[Mapping[str, Any]]:
        res = retrieval_service.search(
            q=case.query, k=default_k, hybrid=True, filters=case.filters or {}
        )
        return res.get("results", [])

    return retrieve


def _build_answerer(generation_service, default_k: int):
    def answer(case: EvalCase) -> Mapping[str, Any]:
        return generation_service.answer(case.query, k=default_k, filters=case.filters or {})

    return answer


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="eval", description="Run the RAG evaluation harness.")
    p.add_argument("--dataset", required=True, help="Path to a golden-set JSONL file.")
    p.add_argument("--k", type=int, default=10, help="Retrieval depth requested per query.")
    p.add_argument(
        "--k-values",
        default="1,3,5,10",
        help="Comma-separated cutoffs for recall/ndcg/hit metrics.",
    )
    p.add_argument(
        "--answer",
        action="store_true",
        help="Also run generation to score faithfulness + citations (slower).",
    )
    p.add_argument("--json", dest="json_out", default=None, help="Write the full report as JSON here.")
    p.add_argument(
        "--fail-under",
        type=float,
        default=None,
        metavar="RECALL5",
        help="Exit non-zero if aggregate recall@5 falls below this threshold (for CI).",
    )
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    k_values = tuple(int(x) for x in str(args.k_values).split(",") if x.strip())

    dataset = load_dataset(args.dataset)
    if not dataset:
        print(f"No cases found in {args.dataset}", file=sys.stderr)
        return 2

    # Imported here so unit tests of the metrics/runner don't require infra.
    from bootstrap import create_services

    svc = create_services()
    svc.db.connect()

    runner = EvalRunner(
        retriever=_build_retriever(svc.retrieval, args.k),
        answerer=_build_answerer(svc.generation, args.k) if args.answer else None,
        k_values=k_values,
    )
    report = runner.run(dataset)

    print(report.render_table())

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        print(f"\nWrote report to {args.json_out}")

    if args.fail_under is not None:
        recall5 = report.aggregate.get("recall@5", 0.0)
        if recall5 < args.fail_under:
            print(
                f"\nFAIL: recall@5 {recall5:.4f} < threshold {args.fail_under:.4f}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
