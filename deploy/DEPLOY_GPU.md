# On-prem GPU deployment — RTX PRO 6000 (96 GB)

End-to-end guide to run the document-intelligence / RAG stack fully on-prem on a
single Blackwell GPU, expose it online over HTTPS, and verify it works.

> For the **step-by-step bring-up + test procedure** (with expected outputs,
> a validation checklist, and a diagnosis playbook) see
> [`HARDWARE_TEST_RUNBOOK.md`](./HARDWARE_TEST_RUNBOOK.md). This file is the
> reference guide; the runbook is what you execute on the VM.

```
                    ┌──────────────── VM (RTX PRO 6000, 96 GB) ────────────────┐
  browser / API ──► │  caddy :80/:443  ──►  api :8000  ──►  db / minio / qdrant │
  (https://DOMAIN)  │   (auto-TLS)          (FastAPI + UI)     (CPU)            │
                    │                         │  ├─ bge-m3 embeddings   (CPU)   │
                    │                         │  └─ bge-reranker        (CPU)   │
                    │                         ├──► llm-text  gpt-oss-120b (GPU) │
                    │                         └──► llm-vision Qwen2.5-VL  (GPU) │
                    └──────────────────────────────────────────────────────────┘
```

The two LLMs fill ~90 GB of VRAM, so **embeddings and reranking run on CPU** in
the API container — that's the intended split, not a limitation.

---

## 1. Prerequisites (on the VM)

| Need | Notes |
|------|-------|
| Ubuntu 22.04/24.04 (or similar) | x86_64 |
| **NVIDIA driver ≥ 570** | Required for Blackwell (sm_120). Check: `nvidia-smi` |
| Docker Engine + Compose v2 | `docker --version`, `docker compose version` |
| **NVIDIA Container Toolkit** | so containers can see the GPU (below) |
| ~150 GB free disk | model weights: gpt-oss ~63 GB, Qwen2.5-VL ~16 GB, bge ~3 GB |
| Open ports 80 + 443 | for Caddy / Let's Encrypt |
| A domain name | DNS **A-record → VM public IP** (for HTTPS) |

Install the NVIDIA Container Toolkit and verify GPU passthrough:

```bash
# https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html
sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker

# Verify a container can see the GPU:
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
```

If that last command prints your GPU, you're ready.

---

## 2. One-time setup

```bash
git clone <your-repo> && cd on_prem_IDP

# Create and edit the env file
make gpu-env
nano deploy/cloud/.env.gpu
```

Set at minimum in `deploy/cloud/.env.gpu`:

- `DOMAIN=rag.yourcompany.com` and `PUBLIC_URL=https://rag.yourcompany.com`
- `IDP_API_KEY=$(openssl rand -hex 32)` — **set this before exposing publicly**
- `POSTGRES_PASSWORD` / `MINIO_ROOT_PASSWORD` — change from defaults
- `HUGGING_FACE_HUB_TOKEN` — from https://huggingface.co/settings/tokens

> Point your DNS A-record at the VM **before** first boot so Caddy can obtain a
> TLS certificate. To skip TLS for a quick IP-only test, set `DOMAIN=:80`.

---

## 3. Build and launch

```bash
make gpu-build      # builds the API image (torch CPU + sentence-transformers)
make gpu-up         # starts everything in the background
```

**First boot downloads ~80 GB of weights** and can take 20–40 min depending on
bandwidth. The API deliberately waits for both LLMs to report healthy before it
accepts traffic, so watch the model load:

```bash
make gpu-logs-llm   # gpt-oss-120b loading; wait for "Application startup complete"
make gpu-ps         # all services should reach (healthy)
make gpu-gpu        # nvidia-smi — confirm both models resident in VRAM
```

Subsequent restarts are fast (weights are cached in `HF_CACHE_DIR`).

---

## 4. Verify it's up

```bash
make gpu-health
# API:        {"ok": true, ...}
# LLM text:   ok
# LLM vision: ok
```

---

## 5. Test it end-to-end

```bash
make gpu-smoke
```

This ingests a tiny memo, waits for the `normalize→extract→chunk→embed`
pipeline, asks *"What is the Q3 2025 marketing budget?"*, and asserts the answer
contains `482000` with citations. **`SMOKE TEST PASSED`** means the full path —
parsing, local embeddings, vector search, rerank, and local LLM generation — is
working.

Then open the UI in a browser:

```
https://rag.yourcompany.com/         # UI (served by the API)
```

Upload a PDF from the sidebar, wait for the ingestion stream to finish, and ask
a question.

### OpenAI-compatible endpoint

The API also exposes an OpenAI-compatible chat route, so existing tooling works:

```bash
curl https://rag.yourcompany.com/v1/chat/completions \
  -H "Authorization: Bearer $IDP_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"rag","messages":[{"role":"user","content":"Summarize the Helios project"}]}'
```

---

## 6. Measure retrieval quality (optional but recommended)

Build a small golden set of real questions + the `doc_id`s that answer them
(see `app/eval/README.md`), then:

```bash
# copy your labelled set into the repo, then run it inside the API container:
make gpu-eval DATASET=app/eval/golden/mine.jsonl ANSWER=1
```

Use this to decide whether to keep the reranker on (it's on by default) and to
catch regressions when you change models or chunking.

---

## 7. Security hardening (before real data)

- **API key on** — `IDP_API_KEY` set; clients send `Authorization: Bearer <key>`.
- **Datastores are private** — Postgres has no host port; MinIO/Qdrant bind to
  `127.0.0.1` only. Only Caddy (80/443) and a localhost-only API port are public.
- **Firewall** — allow just 22/80/443:
  ```bash
  sudo ufw allow 22,80,443/tcp && sudo ufw enable
  ```
- **Document viewing** stays same-origin: citations open via `/ui/open/<doc_id>`
  proxied by the API, so MinIO never needs to be public.
- Change all default passwords in `.env.gpu`.

---

## 8. Day-2 operations

```bash
make gpu-ps                  # status + health
make gpu-logs                # API logs
make gpu-gpu                 # VRAM / utilisation
make gpu-down                # stop (data persists in volumes)
make gpu-up                  # start again (fast — weights cached)
make gpu-reset-db            # wipe tenant data (Postgres rows + vectors) [destructive]
```

### Changing the generation model

Edit `llm-text` `--model` (and the API's `GEN_MODEL`) in
`deploy/cloud/docker-compose.gpu.yml`, then `make gpu-up`. Lighter, faster
option that frees VRAM: `openai/gpt-oss-20b`.

### Changing the embedding model

The embedding dimension **must** match the Qdrant collection. If you switch
away from `bge-m3` (1024-dim), set a **new** `QDRANT_COLLECTION`, update
`EMBEDDING_DIM`, and **re-ingest** all documents — vectors from different models
are not comparable.

---

## 9. Troubleshooting

| Symptom | Cause / fix |
|---------|-------------|
| `llm-text` crashes on boot, `no kernel image` / sm_120 errors | vLLM image lacks Blackwell support. Pin a newer `VLLM_IMAGE` (CUDA 12.8 build) in `.env.gpu`; ensure driver ≥ 570. |
| vLLM `CUDA out of memory` | gpt-oss-120b + vision is tight on 96 GB. Lower `--gpu-memory-utilization` for `llm-text` (e.g. 0.68) and/or `--max-model-len`, or switch text to `openai/gpt-oss-20b`, or drop the vision service. |
| API logs `embed_query_dim_mismatch` | `EMBEDDING_DIM` / `QDRANT_COLLECTION` don't match the model. Use 1024 + `chunks_bgem3_v1` for bge-m3, then re-ingest. |
| API logs `embedding-engine-unavailable` | `OPENAI_API_KEY` is unset (correct) **and** `EMBED_LOCAL_MODEL` not installed/loaded. Confirm the image was built with `INSTALL_ML=true` (`make gpu-build`). |
| First query very slow, then fine | Cold model + first-time bge-m3 / bge-reranker download. Warms up after the first call. |
| Answers say "not enough context" | Nothing indexed yet, or wrong collection. Ingest a doc and confirm via `make gpu-smoke`. |
| Caddy TLS fails | DNS A-record not pointing at the VM yet, or ports 80/443 blocked. Check `make gpu-logs` for `caddy`. Use `DOMAIN=:80` to test without TLS. |
| Model download fails / gated | Set `HUGGING_FACE_HUB_TOKEN`; accept the model's license on its HF page. |
| `nvidia-smi` works on host but not in container | NVIDIA Container Toolkit not configured: re-run the `nvidia-ctk` step in §1 and restart Docker. |

---

## Quick reference

```bash
make gpu-env      # create .env.gpu
make gpu-build    # build API image
make gpu-up       # launch stack
make gpu-logs-llm # watch model load (first boot)
make gpu-health   # health probe
make gpu-smoke    # end-to-end test
make gpu-eval     # retrieval-quality metrics
make gpu-down     # stop
```
