# RAG evaluation harness

Measures retrieval and answer quality so changes to the pipeline (reranker,
HyDE, fusion weights, latency refactors) can be proven rather than guessed.

## Layout

| Module | Responsibility |
|--------|----------------|
| `metrics.py` | Pure functions: `recall@k`, `precision@k`, `hit@k`, `mrr`, `ndcg@k`, `citation_precision/recall`, `fact_coverage`. No infra — unit tested offline. |
| `dataset.py` | `EvalCase` dataclass + JSONL loader/validator. |
| `runner.py` | `EvalRunner` drives any retrieval/answer callable and aggregates metrics overall and per-tag. |
| `cli.py` | Wires the runner to the live `RetrievalService` / `GenerationService`. |
| `golden/sample.jsonl` | Schema docs + placeholder cases. Replace ids with your corpus. |

## Building a golden set

One JSON object per line in a `.jsonl` file (see `golden/sample.jsonl` for the
full schema). Minimum: a `query` plus one of `relevant_chunk_ids`,
`relevant_doc_ids`, or `expected_facts`. Scoring is at **chunk** granularity
when `relevant_chunk_ids` is present, otherwise at **doc** granularity.

Practical way to bootstrap labels: ingest a handful of representative docs, run
real queries through `/answer`, and record the `doc_id`s of the chunks that
actually contained the answer.

## Running

```bash
# retrieval-only metrics (fast, no LLM)
make eval DATASET=app/eval/golden/mine.jsonl

# include faithfulness + citation metrics via generation
make eval DATASET=app/eval/golden/mine.jsonl ANSWER=1 JSON=report.json

# direct, with a CI gate
PYTHONPATH=app python -m eval.cli --dataset <set>.jsonl --fail-under 0.7
```

`--fail-under` exits non-zero if aggregate `recall@5` drops below the threshold,
so the harness doubles as a regression gate in CI.

## Workflow

1. Capture a baseline (`make eval ... JSON=baseline.json`).
2. Change one lever (e.g. enable the reranker).
3. Re-run and diff `aggregate` — keep changes that move `recall@5` / `ndcg@5`
   up without regressing `latency_ms_mean` beyond budget.
