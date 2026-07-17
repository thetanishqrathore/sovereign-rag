.PHONY: up down logs dev build-ui lint-ui typecheck-ui compile-api test-api eval config reset-db \
        gpu-env gpu-build gpu-pull gpu-up gpu-down gpu-ps gpu-logs gpu-logs-llm gpu-gpu \
        gpu-health gpu-smoke gpu-eval gpu-reset-db

up:
	docker compose up -d

down:
	docker compose down

logs:
	docker compose logs -f api

dev:
	cd frontend && npm run dev

build-ui:
	cd frontend && npm run build:copy

lint-ui:
	cd frontend && npm run lint

typecheck-ui:
	cd frontend && npm run typecheck

compile-api:
	python3 -m compileall app

test-api:
	PYTHONPATH=app python3 -m unittest discover -s app/tests

# Run the RAG evaluation harness against a golden set.
# Override DATASET to point at your own labelled JSONL; add ANSWER=1 to also
# score faithfulness/citations via generation (slower, needs an LLM).
DATASET ?= app/eval/golden/sample.jsonl
eval:
	PYTHONPATH=app python3 -m eval.cli --dataset $(DATASET) $(if $(ANSWER),--answer,) $(if $(JSON),--json $(JSON),)

config:
	docker compose config

reset-db:
	docker compose exec api python -c "from main import dbc, TENANT_ID; print(dbc.wipe_tenant_data(TENANT_ID))"

# =============================================================================
# GPU deployment (single RTX PRO 6000 / 96GB) — see deploy/DEPLOY_GPU.md
# =============================================================================
GPU := docker compose -f deploy/cloud/docker-compose.gpu.yml --env-file deploy/cloud/.env.gpu

gpu-env:                ## Create deploy/cloud/.env.gpu from the example (edit it after)
	@test -f deploy/cloud/.env.gpu || (cp deploy/cloud/.env.gpu.example deploy/cloud/.env.gpu && \
	  echo "Created deploy/cloud/.env.gpu — edit DOMAIN, passwords, IDP_API_KEY, HF token.")

gpu-build:             ## Build the API image (includes ML deps: torch CPU + sentence-transformers)
	$(GPU) build api

gpu-pull:              ## Pull the vLLM / datastore / Caddy images
	$(GPU) pull llm-text llm-vision db minio qdrant caddy

gpu-up:                ## Start the full stack in the background
	$(GPU) up -d

gpu-down:              ## Stop the stack (keeps volumes/data)
	$(GPU) down

gpu-ps:                ## Show service status + health
	$(GPU) ps

gpu-logs:              ## Tail API logs
	$(GPU) logs -f api

gpu-logs-llm:          ## Tail the LLM (model-load) logs — watch this on first boot
	$(GPU) logs -f llm-text

gpu-gpu:               ## Show live GPU utilisation / VRAM
	nvidia-smi

gpu-health:            ## Quick health probe of API + both vLLM engines
	@echo "API:"        && curl -fsS http://localhost:8000/healthz && echo
	@echo "LLM text:"   && $(GPU) exec -T llm-text   curl -fsS http://localhost:8000/health && echo " ok"
	@echo "LLM vision:" && $(GPU) exec -T llm-vision curl -fsS http://localhost:8000/health && echo " ok"

gpu-smoke:             ## Run the end-to-end smoke test (ingest -> ask -> verify)
	bash deploy/cloud/smoke_test.sh

gpu-eval:              ## Run the RAG eval harness inside the API container (DATASET=...)
	$(GPU) exec -T api python -m eval.cli --dataset $(or $(DATASET),app/eval/golden/sample.jsonl) $(if $(ANSWER),--answer,)

gpu-reset-db:          ## Wipe tenant data (Postgres rows + vectors) — destructive
	$(GPU) exec -T api python -c "from main import dbc, TENANT_ID; print(dbc.wipe_tenant_data(TENANT_ID))"
