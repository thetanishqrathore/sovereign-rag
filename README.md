<div align="center">

# Sovereign RAG

**On-prem, air-gappable document intelligence — ingest anything, get grounded answers with citations.**

An end-to-end Intelligent Document Processing (IDP) + Retrieval-Augmented Generation (RAG)
platform that runs entirely on your own hardware. No data leaves the box.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.112-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![Qdrant](https://img.shields.io/badge/Qdrant-vectors-DC244C)
![Docker](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

</div>

---

## What it is

**Sovereign RAG** ingests messy real-world documents (PDF, DOCX, PPTX, images) and turns them
into a searchable, citable knowledge base. Ask a question and it returns a grounded answer with
inline footnote citations that deep-link back to the exact page and block in the source document.

It is designed for environments where **data cannot leave the premises** — legal, finance,
healthcare, defense, or any regulated on-prem setting. Every component (vector DB, object store,
metadata DB, embeddings, reranker, and the LLM itself) can run locally on a single GPU box, with
**zero external API calls**. It also runs against cloud LLMs (Gemini/OpenAI) when that's acceptable.

The same core serves two surfaces:
- A polished **React web app** with streaming chat and a source reader, and
- A headless, **OpenAI-compatible API** (`POST /v1/chat/completions`) that drops into existing tooling.

---

## Highlights

- **Hybrid retrieval that actually retrieves well** — dense (vector) + sparse (Postgres full-text)
  search fused with Reciprocal Rank Fusion, then a cross-encoder reranker (`bge-reranker-v2-m3`),
  MMR diversity, per-document caps, and structural graph/window expansion. Not a naïve
  "embed → cosine top-k" toy.
- **Answers you can trust** — a groundedness guard measures answer↔context overlap and refuses to
  fabricate citations; only footnotes the model actually emitted survive, each resolved to a
  same-origin deep link (`/ui/open/{doc}#p-{page}`).
- **Measurable quality** — a from-scratch [evaluation harness](app/eval/) computes
  recall/precision/nDCG/MRR, citation precision/recall, and answer faithfulness over a golden set,
  with a `--fail-under` gate so it doubles as a CI regression guard.
- **Runs on one GPU** — a documented deployment for a single **NVIDIA RTX PRO 6000 (Blackwell, 96 GB)**
  serving `gpt-oss-120b` via vLLM, with local `bge-m3` embeddings and a vision model for scanned pages.
- **Engineered for latency** — batched neighbor fetches (an N+1 collapsed to one SQL round-trip),
  a query-vector LRU cache, a circuit breaker on the vector store, and a cached health probe.
- **Decoupled and testable** — services are wired once via dependency injection; the pure logic
  (metrics, enrichment, generation helpers) is infra-free and unit-tested without a DB or GPU.

---

## Architecture

```mermaid
flowchart LR
    U([User / API client]) -->|question| API[FastAPI]
    API --> RET[Hybrid Retrieval]
    RET --> GEN[Grounded Generation]
    GEN -->|cited answer| U

    subgraph Ingest[Ingestion pipeline]
      direction LR
      DOC([Document]) --> N[Normalize] --> X[Extract] --> C[Chunk] --> G[Graph] --> E[Embed]
    end
    E --> QD[(Qdrant<br/>vectors)]
    X --> PG[(Postgres<br/>blocks + FTS + KG)]
    DOC --> MO[(MinIO<br/>raw + canonical)]

    RET -.reads.-> QD
    RET -.reads.-> PG
    GEN -.links.-> MO
```

**Ingestion** (owned by [`pipeline_orchestrator.py`](app/services/pipeline_orchestrator.py),
which cleans up partial state on failure):

```mermaid
graph LR
    Input(Raw Document<br/>PDF/DOCX/Img) --> Validator{Validate &<br/>Deduplicate}
    Validator -- Duplicate --x Discard([Discard])
    Validator -- Unique --> Router{Content Router}

    subgraph "Normalization (SOTA parsers)"
        Router -- Digital PDF --> Docling[Docling / MinerU]
        Router -- Scanned/Img --> OCR[Tesseract / VLM]
        Router -- Office Doc --> Mammoth[Mammoth / PPTX]
        Docling --> MD(Canonical Markdown/HTML)
        OCR --> MD
        Mammoth --> MD
    end

    MD --> Chunker{Context-Aware<br/>Chunking}
    Chunker --> MetaInjector[Header breadcrumbs<br/>+ layout metadata]
    MetaInjector --> Embedder[Embedding model<br/>OpenAI / local]
    Embedder --> Upsert[(Incremental upsert<br/>to Qdrant)]
```

> A deeper technical walkthrough — retrieval algorithm, grounding, datastore schema, deployment
> topology — lives in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

---

## Tech stack

| Layer | Technology |
|---|---|
| **API** | FastAPI, Pydantic-settings, `psycopg` 3 (pooled), background job worker |
| **Retrieval** | Qdrant (vectors), Postgres FTS (keyword), `sentence-transformers` reranker |
| **Storage** | Postgres 16 (metadata, blocks, knowledge graph), MinIO/S3 (raw + canonical blobs) |
| **LLMs** | OpenAI-compatible — Gemini/OpenAI (cloud) or vLLM/Ollama (local) |
| **Parsing** | PyMuPDF, pdfplumber, MinerU, Docling, Mammoth, Tesseract, Qwen2.5-VL |
| **Frontend** | React 18, Vite, Tailwind, TanStack Query, framer-motion |
| **Infra** | Docker Compose, Caddy (auto-TLS), multi-stage builds |

---

## Quickstart (CPU / Docker)

Brings up the API, Postgres, MinIO, and Qdrant. Defaults to OpenAI embeddings + Gemini generation
(set keys in `.env`), or point it at a local LLM (see [air-gapped profile](#air-gapped--local-llms)).

```bash
cp env-example.txt .env          # then edit: set OPENAI_API_KEY / GEMINI_API_KEY (or local endpoints)
make up                          # docker compose up — api + db + minio + qdrant
make build-ui                    # build the React UI into app/ui (served by the API)
```

Open **http://localhost:8000** for the web app, or hit the API directly:

```bash
# Ingest a document and index it (async pipeline)
curl -F 'files=@invoice.pdf' 'http://localhost:8000/pipeline/ingest_index?async_process=true'

# Ask a grounded question
curl -X POST http://localhost:8000/answer \
  -H 'Content-Type: application/json' \
  -d '{"q": "What is the total amount due?", "k": 8}'
```

`OpenAPI` docs are served at **/docs**.

### Air-gapped / local LLMs

The generation and embedding layers speak standard interfaces, so any OpenAI-compatible server
works with no code changes — just environment variables:

```bash
# Generation via a local vLLM/Ollama server
GEN_BASE_URL=http://vllm:8000/v1
GEN_MODEL=meta-llama/Llama-3.1-8B-Instruct

# Local embeddings (no OpenAI). Align the index dimension + collection!
EMBED_LOCAL_MODEL=BAAI/bge-m3
EMBEDDING_DIM=1024
QDRANT_COLLECTION=chunks_bgem3_v1
```

---

## On-prem GPU deployment

A full deployment guide targets a single **NVIDIA RTX PRO 6000 (Blackwell, 96 GB)**:

| Service | Model | Runs on |
|---|---|---|
| Generation | `gpt-oss-120b` (MXFP4 MoE) via vLLM | GPU |
| Vision (scanned pages) | `Qwen2.5-VL-7B-Instruct` via vLLM | GPU |
| Embeddings + rerank | `bge-m3` (1024-dim) + `bge-reranker-v2-m3` | CPU |
| Reverse proxy | Caddy (automatic Let's Encrypt TLS) | — |

```bash
make gpu-env gpu-build gpu-up     # configure, build, launch the GPU stack
make gpu-health gpu-smoke         # health check + end-to-end smoke test
make gpu-logs-llm                 # watch the model load on first boot
```

See **[deploy/DEPLOY_GPU.md](deploy/DEPLOY_GPU.md)** for the full guide (prerequisites, model sizing,
VRAM budgeting, security hardening, troubleshooting) and
**[deploy/HARDWARE_TEST_RUNBOOK.md](deploy/HARDWARE_TEST_RUNBOOK.md)** for the bring-up procedure.

---

## API surface

| Endpoint | Purpose |
|---|---|
| `POST /pipeline/ingest_index` | Multipart upload → store → async ingest/index pipeline |
| `POST /answer` | Grounded answer + citations (JSON) |
| `POST /answer_stream` | Server-sent-events token stream |
| `POST /v1/chat/completions` | **OpenAI-compatible** chat endpoint (drop-in) |
| `GET /ui/status/{doc_id}` | Pipeline status: `{normalized, extracted, chunked, embedded, state}` |
| `GET /ui/open/{doc_id}` | Same-origin document proxy (object store never goes public) |
| `GET /healthz` | Liveness (db + minio + qdrant), unauthenticated |

Set `IDP_API_KEY` to require `Bearer` auth on all application routes (the UI, static assets, and
`/healthz` stay open).

---

## Evaluation

Quality is measured, not asserted. The harness ([`app/eval/`](app/eval/)) runs any retrieval
callable over a golden set of `EvalCase`s and reports metrics per-tag and overall:

```bash
make eval DATASET=app/eval/golden/sample.jsonl              # retrieval metrics
make eval DATASET=app/eval/golden/sample.jsonl ANSWER=1     # + faithfulness & citation metrics
```

- **Retrieval:** `recall@k`, `precision@k`, `hit@k`, `MRR`, `nDCG@k`
- **Answer:** `fact_coverage` (faithfulness), `citation_precision`, `citation_recall`
- **CI gate:** `--fail-under RECALL5=0.8` exits non-zero on regression

> The shipped golden set is a schema + placeholder cases — point it at your own corpus to get
> real numbers.

---

## Configuration

Configuration is environment-driven ([`app/core/config.py`](app/core/config.py)); see
[`env-example.txt`](env-example.txt) for the full list. A few that matter:

| Variable | Default | Notes |
|---|---|---|
| `IDP_API_KEY` | *(unset)* | When set, requires Bearer auth on app routes |
| `EMBED_LOCAL_MODEL` | *(unset)* | e.g. `BAAI/bge-m3` for fully-local embeddings |
| `EMBEDDING_DIM` / `QDRANT_COLLECTION` | `3072` / `chunks_te3large_v1` | **Must match the embedding model** |
| `RERANK_ENABLED` | `true` | Cross-encoder rerank; degrades gracefully if unavailable |
| `HYBRID_MODE` / `HYBRID_ALPHA` | `rrf` / `0.7` | Fusion strategy and dense/sparse weight |
| `GEN_BASE_URL` / `GEN_MODEL` | Gemini | Any OpenAI-compatible endpoint |

> ⚠️ **Embedding dimension must match the Qdrant collection.** OpenAI `text-embedding-3-large` is
> 3072-dim; local `bge-m3` is 1024-dim. Vectors from different models are not comparable — switching
> models requires a **new collection and a full re-ingest**. A single shared embedding engine is used
> for both ingest and query so documents and questions are always in the same space.

---

## Project layout

```
app/
  api/         FastAPI routers (answer, pipeline, v1_openai, ui, admin, …)
  services/    ingestion · normalization · extraction · chunking · graph
               retrieval · generation · enrichment · pipeline_orchestrator · task_queue
  infra/       db.py (Postgres) · qdrant.py · minio_store.py · storage.py
  eval/        evaluation harness (metrics, golden-set runner, CLI)
  core/        config, security, interfaces
  tests/       unittest suite (infra-free units run anywhere)
frontend/src/  React app — ChatPane, SourceDrawer, Dashboard, Sidebar, api/ (TanStack Query)
deploy/        GPU deployment stack, guides, runbooks
```

---

## Testing

```bash
make test-api            # unittest suite (pure-logic units run without infra)
cd frontend && npm run lint && npm run typecheck
```

Pure logic (eval metrics, enrichment heuristics, generation helpers) is deliberately infra-free and
unit-tested; retrieval/generation integration tests skip automatically when DB/Qdrant aren't present
and run in full inside the container.

---

## Roadmap & honest limitations

- **Structured extraction is opt-in.** Invoice/contract field extraction and the total-spend metric
  run via an explicit endpoint (`POST /structured/index/{doc_id}`), not the default pipeline — index
  documents first before relying on finance enrichment.
- **Golden set is a template.** Retrieval quality numbers are only as good as the corpus you point the
  harness at; the shipped set is illustrative.
- **Single-GPU vision trade-off.** On one 96 GB card, `gpt-oss-120b` + a vision model is tight; the
  reference GPU config runs text-only by default (re-enable vision with a smaller generation model).

---

## License

[MIT](LICENSE) © 2026 Tanishq Rathore

Built by **Tanishq Rathore** — [GitHub](https://github.com/thetanishqrathore).
