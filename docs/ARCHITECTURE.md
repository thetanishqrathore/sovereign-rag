# Architecture

A technical walkthrough of how **Sovereign RAG** turns raw documents into grounded, cited answers.
This complements the [README](../README.md) with the internals worth understanding before extending
the system.

- [Design goals](#design-goals)
- [Ingestion pipeline](#ingestion-pipeline)
- [Datastores](#datastores)
- [Embedding engine](#embedding-engine)
- [Retrieval engine](#retrieval-engine)
- [Generation & grounding](#generation--grounding)
- [Evaluation harness](#evaluation-harness)
- [API & auth](#api--auth)
- [Frontend](#frontend)
- [Deployment topology](#deployment-topology)
- [Notable engineering decisions](#notable-engineering-decisions)

---

## Design goals

1. **On-prem / air-gappable.** Every dependency — vector DB, object store, metadata DB, embeddings,
   reranker, and the LLM — can run locally. Cloud LLMs are supported but never required.
2. **Grounded, auditable answers.** Every claim is traceable to a source block via footnote citations
   that deep-link to the page. The system prefers to say "not in the context" over hallucinating.
3. **Decoupled and testable.** Services are constructed once and injected. Pure logic is kept free of
   I/O so it can be unit-tested without a database, vector store, or GPU.
4. **Measured quality.** Retrieval and answer quality are evaluated with an explicit metric harness,
   not vibes.

Services follow a common shape: they take `db`, `tenant_id`, and a structured logger, and are wired
together in [`app/bootstrap.py`](../app/bootstrap.py) (`create_services()`), started via
[`app/lifespan.py`](../app/lifespan.py) — which also boots the background job worker.

---

## Ingestion pipeline

The pipeline is a single, ordered sequence owned by
[`pipeline_orchestrator.py`](../app/services/pipeline_orchestrator.py):

```
normalize → extract → chunk → graph → embed
```

Each stage is idempotent and re-runnable. On failure the orchestrator records the failing stage and
performs best-effort downstream cleanup (delete vectors, clear graph, drop chunks/blocks) while
preserving earlier-stage outputs — so a re-run resumes cleanly instead of duplicating state.

| Stage | Service | What it does |
|---|---|---|
| **Ingest** | `ingestion.py` | Stream upload → `sha256`/`crc32` → MIME sniff → **dedupe by hash** → store raw bytes in MinIO under a content-addressed key → insert a `documents` row. Also supports URL ingestion behind an **SSRF guard** that blocks private/loopback/link-local addresses. |
| **Normalize** | `normalization.py` | Convert any input to canonical HTML + a **manifest** of typed artifacts (header/paragraph/list/table/code/image). Adapter chain: VLM → MinerU/Docling → built-in converters → simple fallback. |
| **Extract** | `extraction.py` | Manifest/HTML → typed **blocks** (page, span, type, metadata) in Postgres; strips repeated headers/footers; injects DOM anchors for deep-linking. |
| **Chunk** | `chunking.py` | Adaptive strategy (tiny / layout-aware / section-based) with token-target packing, overlap, **header-breadcrumb prefixing**, tables as their own chunks, and tiny-orphan merging. |
| **Graph** | `graph.py` | A structural knowledge graph (`kg_nodes` / `kg_edges`) with `contains` (header hierarchy) and `follows` (sequence) edges — later used to expand retrieval context. |
| **Embed** | `embedder.py` | **Incremental** upsert: existing Qdrant checksums are scrolled, only changed chunks are re-embedded, stale points deleted. Embed text is prefixed with layout hints and header breadcrumbs. |

Long-running ingest is dispatched to a background worker (see [API & auth](#api--auth)).

---

## Datastores

Three stores, each with a clear responsibility:

### Postgres — metadata, text, graph
[`infra/db.py`](../app/infra/db.py) uses `psycopg` 3 with a connection pool. The schema is idempotent
and split into phases in `init_schema()`: `events`, `documents` (unique on `(tenant_id, sha256)`),
`blobs`, `normalizations`, `blocks`, `chunk_plans`, `chunks`, `kg_nodes`/`kg_edges`, `jobs`, and the
structured `invoices`/`invoice_line_items`/`contracts` tables.

- **Full-text search** lives on `chunks.text` via a GIN `to_tsvector('english')` index, queried with
  `websearch_to_tsquery` + `ts_rank_cd`.
- **Performance indexes** (`ensure_perf_indexes()`) cover the hot query paths (events by tenant/time,
  documents by recency, chunks by doc/span).
- Notable methods: `keyword_search_chunks` (FTS), `fetch_graph_neighbors` (recursive CTE over the KG),
  `fetch_neighbor_chunks_batch` (batched window expansion — see below), and `reap_stuck_jobs`.

### MinIO / S3 — blobs
[`infra/minio_store.py`](../app/infra/minio_store.py) (writes) and
[`infra/storage.py`](../app/infra/storage.py) (presigning). Two buckets:
- **raw** — content-addressed at `sha256/aa/bb/<hash>` (natural dedupe).
- **canonical** — normalized artifacts keyed `<doc_id>/v1/index.html` + `manifest.json`.

Citations prefer the **same-origin `/ui/open/{doc_id}` proxy** so the object store never needs to be
internet-reachable.

### Qdrant — vectors
[`infra/qdrant.py`](../app/infra/qdrant.py). Collection distance and dimension come from config.
Payloads carry `tenant_id/doc_id/chunk_id/pages/spans/types/context_headers/uri/checksum/model`, and
`get_existing_checksums` powers incremental re-embedding.

---

## Embedding engine

A **single** `EmbeddingEngine` ([`embedding_engine.py`](../app/services/embedding_engine.py)) is
constructed once and injected into **both** the ingest path (`EmbeddingService`) and the query path
(`RetrievalService`). This guarantees documents and queries are embedded with the same model — a
common and subtle source of silent RAG quality loss when ingest and query drift apart.

**Resolution order:** OpenAI (if `OPENAI_API_KEY`) → local `SentenceTransformer(EMBED_LOCAL_MODEL)` →
a hash fallback allowed only in dev/test. Local dimensions are **probed at init**.

**The dimension gotcha:** OpenAI `text-embedding-3-large` = 3072-dim → collection `chunks_te3large_v1`;
local `bge-m3` = 1024-dim → `chunks_bgem3_v1`. Both ingest and query enforce `engine.dim == index.dim`
and raise a clear error on mismatch. Vectors from different models are not comparable, so switching
models means a **new collection + full re-ingest**.

---

## Retrieval engine

The heart of the system ([`retrieval.py`](../app/services/retrieval.py)). `search(q, k, hybrid=True)`
runs a multi-stage pipeline — this is what separates it from a naïve top-k lookup:

1. **Domain enrichment (pre-retrieval).** Pluggable enrichers (behind a `DomainEnricher` protocol) can
   narrow `doc_ids`/`types` and supply a date range. The default ships an invoice enricher; pass
   `enrichers=[]` for fully domain-agnostic retrieval.
2. **Dense leg.** Query embedding (guarded by the dim check and a **256-entry LRU cache** so retried/
   repeated queries skip re-encoding), Qdrant search wrapped in a **circuit breaker**, then post-filters,
   a **recency boost**, and a **graph-context boost** (header-term overlap; numeric-query → table bias).
3. **Graph expansion.** For top hits, fetch KG neighbors (children, parents, shared-parent siblings) and
   fold them in as lower-weighted candidates — recovering context that pure vector similarity misses.
4. **Keyword leg.** Postgres full-text search with domain-synonym enrichment and structured filters
   (filename/vendor/uri).
5. **Fusion.** `HYBRID_MODE=rrf` (default): `score = α·1/(60+rank_dense) + (1−α)·1/(60+rank_sparse)`
   with `α = 0.7`. `norm` mode min-max normalizes each leg before blending.
6. **Cross-encoder rerank** (on by default). `bge-reranker-v2-m3` scores `(query, chunk)` pairs and
   reorders the top candidates. **Degrades gracefully** — if the model/library is unavailable, fusion
   order stands.
7. **MMR diversity** (`λ = 0.65`) → greedy relevance-vs-redundancy selection over token sets.
8. **Per-doc cap** (default 3) so one document can't dominate the context.
9. **Safety net** — if everything filtered to empty, fall back to the longest (or longest *table*)
   chunks so numeric questions still get something to work with.
10. **Window expansion** — stitch the previous/next neighbor chunks around the top hits for continuity.

### Latency work

- **N+1 → 1.** Window expansion previously issued up to 10 serial queries per search. It's now a single
  round-trip via `fetch_neighbor_chunks_batch`, using `unnest(... ) WITH ORDINALITY` and two
  `LEFT JOIN LATERAL` sub-selects.
- **Query-vector LRU cache** avoids re-encoding identical queries.
- **Circuit breaker** on the Qdrant call fails fast instead of hanging when the vector store is down.
- **Cached health probe** (`/healthz`) with a short TTL.

---

## Generation & grounding

[`generation.py`](../app/services/generation.py) orchestrates the answer:

1. **Fast paths** — a greeting short-circuit, and an optional fact-lookup path (SQL-first resolvers for
   things like invoice totals) gated by a confidence threshold, falling back to full RAG otherwise.
2. **Context packing** — retrieved hits become numbered `[^n]` source blocks under a token budget, with
   per-doc caps. Enrichers may prepend a synthetic grounded hit (e.g. a computed total).
3. **Prompting** — the model is instructed to cite with footnotes, write GitHub-flavored Markdown, and
   **never name filenames**. Output must be strict JSON matching a schema (`answer`, `citations`,
   `confidence`), validated with a lenient-extraction fallback and one stricter retry.
4. **Grounding guard** — `_groundedness()` scores token + number overlap between the answer and its
   context. Below the threshold (or with no citations), the answer is flagged and prefixed with a
   "limited context" note. Final confidence blends model confidence with groundedness.
5. **Citation honesty** — only footnotes the model actually emitted are kept (it does **not** invent
   "the first two sources"); each resolves to a same-origin deep link plus a best-effort presigned URL.
6. **Streaming** — true token streaming over SSE when enabled, bridging a threaded LLM iterator to an
   async queue and **cancelling upstream generation if the client disconnects**.

All generation goes through an OpenAI-compatible provider, so cloud (Gemini/OpenAI) and local
(vLLM/Ollama) differ only by `GEN_BASE_URL` + `GEN_MODEL`.

---

## Evaluation harness

[`app/eval/`](../app/eval/) is deliberately infra-free and unit-tested:

- **`metrics.py`** — pure functions: `recall@k`, `precision@k`, `hit@k`, `MRR`, `nDCG@k`,
  `citation_precision/recall`, and `fact_coverage` (number-normalized so `1,200.00` matches `1200`).
- **`dataset.py`** — a frozen `EvalCase` + JSONL loader/validator. Scores at **chunk** granularity when
  relevant chunk ids are provided, else at **doc** granularity.
- **`runner.py`** — drives any retrieval callable (and optional answerer), aggregates overall and
  per-tag, survives bad cases, and tracks per-case latency.
- **`cli.py`** — wires the runner to the live services, with `--answer` (adds faithfulness/citation
  metrics) and `--fail-under` (CI regression gate).

---

## API & auth

FastAPI routers live in [`app/api/`](../app/api/). Highlights:

- `POST /answer` / `POST /answer_stream` — grounded answer (JSON / SSE).
- `POST /pipeline/ingest_index` — multipart upload → store → queue the async pipeline.
- `POST /v1/chat/completions` — OpenAI-compatible; runs RAG and appends a sources footer.
- `GET /ui/open/{doc_id}` — same-origin document proxy (streams from MinIO with `SAMEORIGIN`).
- `POST /admin/reset` — destructive workspace wipe, guarded by an explicit confirmation string.

**Auth:** setting `IDP_API_KEY` requires a `Bearer` token (validated with `hmac.compare_digest`) on all
application routes; the UI, static assets, and `/healthz` stay open. Unset ⇒ open dev mode (logged
loudly at startup).

**Background work:** a `TaskQueueWorker` ([`task_queue.py`](../app/services/task_queue.py)) polls a
`jobs` table with `FOR UPDATE SKIP LOCKED`, dispatches ingest/index jobs, and includes a **zombie-job
reaper** that re-queues or fails jobs stuck past a timeout.

---

## Frontend

A React 18 + Vite + Tailwind SPA ([`frontend/src/`](../frontend/src/)) served by the API. Server state
is centralized in a **TanStack Query** layer (`api/queries.js`) — health, docs, dashboard stats, and job
status are hooks with sensible polling, replacing per-component `setInterval` sprawl.

Key components: `ChatPane` (SSE streaming with cancel-on-unmount), `SourceDrawer` (an in-app reader that
deep-links to the source block and injects dark-mode styles into the iframe), `Sidebar` (live ingestion
progress per stage), and `Dashboard` (metrics + activity). The whole app is wrapped in an
`ErrorBoundary`.

---

## Deployment topology

**CPU stack** (root `docker-compose.yml`) — `api` + Postgres + MinIO + Qdrant, defaulting to OpenAI
embeddings and Gemini generation. Suitable for cloud or a modest VM.

**GPU stack** ([`deploy/`](../deploy/)) — targets a single **RTX PRO 6000 (96 GB)**:

- `llm-text` — vLLM serving `gpt-oss-120b` (the reasoning/answer engine) on GPU.
- `llm-vision` — vLLM serving `Qwen2.5-VL-7B-Instruct` for scanned/image pages on GPU.
- `api` — runs `bge-m3` embeddings (1024-dim) + `bge-reranker-v2-m3` on **CPU** (deliberate: the two
  LLMs fill most of the VRAM).
- `caddy` — reverse proxy with automatic TLS; only 80/443 are public, everything else binds to
  `127.0.0.1`.

Both LLM services use healthchecks that pass only once the model is loaded, and the API waits on them —
so first boot blocks on model load rather than failing. See
[`deploy/DEPLOY_GPU.md`](../deploy/DEPLOY_GPU.md) and
[`deploy/HARDWARE_TEST_RUNBOOK.md`](../deploy/HARDWARE_TEST_RUNBOOK.md).

---

## Notable engineering decisions

- **Dependency-injected service graph.** One `create_services()` builds everything; `main.py` stays a
  thin `create_app()`. Makes the system easy to test and reason about.
- **Pure logic is infra-free.** Metrics, enrichment heuristics, and generation helpers have no I/O and
  are unit-tested without a DB or GPU — fast, deterministic tests.
- **Pluggable domain enrichment.** Vertical-specific heuristics (invoices/finance) live entirely behind
  a `Protocol`; the retrieval/generation hot paths stay domain-agnostic.
- **Retrieval quality as a first-class concern.** Hybrid fusion + rerank + MMR + graph/window expansion
  + a groundedness guard — with an eval harness to prove changes actually help.
- **Operational maturity.** Content-addressed dedupe, incremental re-embedding, idempotent stage
  re-runs with cleanup, a job worker with a zombie reaper, and a same-origin document proxy so object
  storage never goes public.
