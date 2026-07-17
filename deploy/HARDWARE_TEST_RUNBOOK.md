# Hardware bring-up & test runbook — RTX PRO 6000 (96 GB)

> **If you are a Claude/AI session picking this up on the VM:** this is your full
> context. Read `CLAUDE.md` (repo root) for the system map, then follow this
> runbook top-to-bottom. Each step lists the **command**, the **expected
> result**, and **what to do if it fails**. The goal is to bring the on-prem
> stack up on the GPU and prove the end-to-end RAG path works.

---

## 0. What "working" means (definition of done)

The system is verified when **all** of these are true:

1. `make gpu-ps` shows `api`, `llm-text`, `llm-vision`, `db`, `minio`, `qdrant`,
   `caddy` all `Up` and the health-checked ones `(healthy)`.
2. `make gpu-health` returns `{"ok": true}` for the API and `ok` for both engines.
3. `make gpu-smoke` prints **`SMOKE TEST PASSED`**.
4. The browser UI at `https://<DOMAIN>/` loads, a PDF can be uploaded, and a
   question returns a grounded answer with at least one citation.
5. `nvidia-smi` shows both models resident and the box is not OOM-looping.

Optional but recommended: `make gpu-eval ANSWER=1` against a real golden set
shows non-trivial `recall@5` / `nodcg@5` and `fact_coverage`.

---

## 1. System recap

```
caddy :80/:443 (auto-TLS)  ──►  api :8000 (FastAPI + UI, bge-m3 + reranker on CPU)
                                   ├─► llm-text   vLLM openai/gpt-oss-120b      (GPU)
                                   └─► llm-vision vLLM Qwen2.5-VL-7B-Instruct   (GPU)
api also talks to:  db (Postgres) · minio (S3) · qdrant (vectors)   [all private]
```

- The two LLMs consume ~90 GB of VRAM ⇒ **embeddings/rerank run on CPU** in the
  API container. This is intentional.
- The API serves the built UI and the OpenAI-compatible `/v1` route, and runs the
  background ingestion worker in-process.

**Ports:** only `80`/`443` (Caddy) are public. `api:8000`, `minio:9000/9001`,
`qdrant:6333` bind to `127.0.0.1` only.

---

## 2. Pre-flight checklist

Run these and confirm each before deploying:

| Check | Command | Expected |
|-------|---------|----------|
| GPU + driver | `nvidia-smi` | RTX PRO 6000 visible, **driver ≥ 570** |
| Docker | `docker --version && docker compose version` | Compose v2 |
| GPU in containers | `docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi` | prints the GPU |
| Disk | `df -h ~` | ≥ 150 GB free (weights) |
| Ports free | `sudo ss -tlnp \| grep -E ':80\|:443'` | nothing already bound |
| DNS (for TLS) | `dig +short <DOMAIN>` | resolves to this VM's public IP |

If the GPU-in-container check fails: install the **NVIDIA Container Toolkit**,
then `sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`.

---

## 3. Configure

```bash
cd on_prem_IDP
git checkout overhaul/rag-eval-latency-frontend   # until merged to main
make gpu-env                                       # creates deploy/cloud/.env.gpu
nano deploy/cloud/.env.gpu
```

Set, at minimum:
- `DOMAIN` + `PUBLIC_URL` (use `DOMAIN=:80` to skip TLS for a pure IP test)
- `IDP_API_KEY=$(openssl rand -hex 32)`
- `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` (change from defaults)
- `HUGGING_FACE_HUB_TOKEN`

---

## 4. Bring-up (first boot is slow — downloads ~80 GB)

```bash
make gpu-build      # ~5–15 min: builds API image (torch CPU + sentence-transformers)
make gpu-up         # starts everything; LLM weight download begins
make gpu-logs-llm   # WATCH THIS — gpt-oss-120b loading
```

**Expected in `gpu-logs-llm`:** download progress, then weight loading, then:
```
INFO ... Application startup complete.
INFO ... Uvicorn running on http://0.0.0.0:8000
```
That can take **20–40 min** on first boot (gpt-oss ~63 GB + Qwen2.5-VL ~16 GB +
bge models). The API stays "starting" until both engines are healthy (by design).

Track readiness:
```bash
make gpu-ps         # wait for llm-text / llm-vision -> (healthy), then api -> Up
make gpu-gpu        # nvidia-smi: both models resident, VRAM ~85–92 GB used
```

---

## 5. Health verification

```bash
make gpu-health
```
Expected:
```
API:        {"ok": true, ...}
LLM text:   ok
LLM vision: ok
```
If the API line fails but engines are `ok`: the API may still be booting the
embedder/reranker — wait 30–60 s and retry.

---

## 6. Functional tests

### 6a. Automated end-to-end smoke test

```bash
make gpu-smoke
```
This ingests a memo (*"Q3 2025 marketing budget is 482000 dollars"*), waits for
`normalize→extract→chunk→embed`, asks the budget question, and asserts the answer
contains `482000` with citations.

**Expected:** step-by-step output ending in **`SMOKE TEST PASSED`**.
First run is slower (bge-m3 + reranker download on first use, ~1–2 min).

### 6b. Manual UI test

Open `https://<DOMAIN>/` (or `http://<VM_IP>/`). Upload a real PDF from the
sidebar; watch the ingestion stream complete; ask a question about it. Expect a
streamed answer with source chips that open a reader view.

### 6c. OpenAI-compatible endpoint

```bash
source deploy/cloud/.env.gpu
curl -s https://$DOMAIN/v1/chat/completions \
  -H "Authorization: Bearer $IDP_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"rag","messages":[{"role":"user","content":"What documents do you have?"}]}' | python3 -m json.tool
```
Expect a normal chat-completion JSON response.

### 6d. Retrieval-quality eval (optional, recommended)

Label ~15–30 real questions with the `doc_id`s that answer them (see
`app/eval/README.md`), copy the JSONL into the repo, then:
```bash
make gpu-eval DATASET=app/eval/golden/mine.jsonl ANSWER=1
```
Expect a metrics table (`recall@5`, `ndcg@5`, `fact_coverage`, …). Use it to
confirm the reranker helps (toggle `RERANK_ENABLED` and compare).

---

## 7. Diagnosis playbook (symptom → cause → fix)

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| `llm-text` exits on boot; logs mention `sm_120` / `no kernel image` | vLLM image too old for Blackwell | Pin a newer `VLLM_IMAGE` (CUDA 12.8 build) in `.env.gpu`; ensure driver ≥ 570; `make gpu-up` |
| vLLM `CUDA out of memory` (one or both engines) | 120b + vision too tight on 96 GB | Lower `llm-text --gpu-memory-utilization` to `0.68`, and/or `--max-model-len 16384`; or switch text model to `openai/gpt-oss-20b`; or drop `llm-vision` |
| API logs `embed_query_dim_mismatch` | `EMBEDDING_DIM`/`QDRANT_COLLECTION` ≠ model | Must be `1024` + `chunks_bgem3_v1` for bge-m3; then re-ingest |
| API logs `embedding-engine-unavailable` | local embedder not installed/loaded | Confirm image built with `INSTALL_ML=true` (`make gpu-build`); `OPENAI_API_KEY` must stay empty |
| `make gpu-smoke` hangs at "waiting for indexing" | worker not processing / parse failure | `make gpu-logs` and look for `PIPELINE_FAIL`; check the doc's `mime`; VLM engine healthy? |
| Answers say "not enough context" | nothing indexed / wrong collection | Ingest a doc; confirm with `gpu-smoke`; verify `QDRANT_COLLECTION` |
| Caddy TLS fails (cert errors) | DNS not pointing at VM, or 80/443 blocked | `dig +short <DOMAIN>`; open firewall; check `make gpu-logs` for caddy; use `DOMAIN=:80` to test without TLS |
| Model download 401/403 | gated model / no token | Set `HUGGING_FACE_HUB_TOKEN`; accept the model license on its HF page |
| First query slow then fine | cold models + first embedder/reranker load | Expected; warms after first call |
| `nvidia-smi` works on host, not in container | container toolkit not configured | Re-run the `nvidia-ctk` step (§2) and restart Docker |

Useful while diagnosing:
```bash
make gpu-ps          # service status + health
make gpu-logs        # API logs (ingestion/retrieval/generation events)
make gpu-logs-llm    # text-LLM logs
make gpu-gpu         # VRAM / utilisation
docker compose -f deploy/cloud/docker-compose.gpu.yml --env-file deploy/cloud/.env.gpu logs llm-vision
```

---

## 8. Performance tuning knobs

- **VRAM fit:** `--gpu-memory-utilization` (text 0.72 / vision 0.20 default) and
  `--max-model-len` in `docker-compose.gpu.yml`.
- **Answer latency / context size:** API `GEN_TOKEN_BUDGET`, `K` per query.
- **Retrieval quality vs latency:** `RERANK_ENABLED`, `RERANK_TOPN`, `HYBRID_ALPHA`,
  `MMR_LAMBDA`, `VECTOR_TOPN` (env on the `api` service). Validate changes with
  `make gpu-eval` rather than by feel.
- **Throughput:** for many concurrent users, a smaller text model (`gpt-oss-20b`)
  frees VRAM for larger KV cache / batching.

After editing the compose or `.env.gpu`: `make gpu-up` re-applies (weights are
cached, so restarts are fast).

---

## 9. Operations

```bash
make gpu-down        # stop (data persists in named volumes)
make gpu-up          # start again (fast)
make gpu-reset-db    # wipe tenant data (Postgres rows + vectors) — DESTRUCTIVE
make gpu-eval        # quality metrics inside the API container
```
Data lives in Docker volumes (`pgdata`, `minio`, `qdrant_storage`); weights in
`HF_CACHE_DIR`. `make gpu-down` does **not** delete them.

---

## 10. Known risks / open items (carry these into testing)

1. **VRAM headroom is ~6 GB.** gpt-oss-120b + Qwen2.5-VL is a tight fit on 96 GB.
   The utilisation fractions are a starting estimate and may need tuning on real
   hardware (see §7 OOM row).
2. **Blackwell (sm_120) + vLLM:** confirm the pinned image actually has sm_120
   kernels. If not, bump `VLLM_IMAGE`.
3. **Reranker/embedder first-load:** bge-m3 + bge-reranker download on first
   ingest/query inside the API container — the very first request is slow.
4. **Eval baseline not yet captured:** no golden set exists for this corpus yet;
   build one to make quality measurable and to justify keeping rerank on.
5. **`datetime.utcnow()` deprecation warnings** in date parsing are benign
   (behaviour preserved); safe to ignore.

---

## 11. Quick reference

```bash
# bring up
make gpu-env && nano deploy/cloud/.env.gpu
make gpu-build && make gpu-up
make gpu-logs-llm                 # watch first-boot model load

# verify
make gpu-ps && make gpu-health
make gpu-smoke                    # -> SMOKE TEST PASSED

# use
open https://<DOMAIN>/            # UI
#   POST https://<DOMAIN>/v1/chat/completions   (OpenAI-compatible)

# measure / operate
make gpu-eval DATASET=… ANSWER=1
make gpu-logs | gpu-gpu | gpu-down | gpu-reset-db
```
