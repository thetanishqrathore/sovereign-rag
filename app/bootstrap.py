from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from qdrant_client import QdrantClient

from core.security import get_api_key

from api.admin import create_admin_router
from api.answer import create_answer_router
from api.chunk import create_chunk_router
from api.dashboard import create_dashboard_router
from api.embed import create_embed_router
from api.extract import create_extract_router
from api.feedback import create_feedback_router
from api.jobs import create_jobs_router
from api.metrics import create_metrics_router
from api.normalize import create_normalize_router
from api.pipeline import create_pipeline_router, create_smart_ingest_router
from api.route import create_route_router
from api.search import create_search_router
from api.structured import create_structured_router
from api.ui import create_ui_router
from api.v1_openai import create_openai_router
from core.config import settings
from infra.db import DBClient
from infra.minio_store import MinioStore
from infra.qdrant import QdrantIndex
from lifespan import lifespan
from services.chunking import ChunkingService
from services.embedder import EmbeddingService
from services.embedding_engine import EmbeddingEngine
from services.extraction import ExtractionService
from services.generation import GenerationService
from services.graph import KnowledgeGraphService
from services.ingestion import IngestionService
from services.li_bridge import init_llamaindex
from services.normalization import NormalizationService
from services.pipeline_orchestrator import PipelineOrchestrator
from services.retrieval import RetrievalService
from services.router import QueryRouter
from services.structured import StructuredIndexerService
from services.task_queue import TaskQueueWorker

init_llamaindex()


def jlog(level: str, message: str, **kw):
    payload = {
        "level": level,
        "ts": datetime.now(timezone.utc).isoformat(),
        "message": message,
        **kw,
    }
    print(json.dumps(payload, default=str), flush=True)


@dataclass
class AppServices:
    db: DBClient
    store_raw: MinioStore
    store_canonical: MinioStore
    store: MinioStore
    qdrant_health: QdrantClient
    qdr: QdrantIndex
    embedding_engine: EmbeddingEngine
    ingestion: IngestionService
    normalization: NormalizationService
    extraction: ExtractionService
    chunking: ChunkingService
    graph: KnowledgeGraphService
    embedding: EmbeddingService
    pipeline: PipelineOrchestrator
    retrieval: RetrievalService
    query_router: QueryRouter
    generation: GenerationService
    structured: StructuredIndexerService
    worker: TaskQueueWorker
    tenant_id: str
    log: Callable[..., None]


def create_services() -> AppServices:
    db = DBClient(
        host=settings.db_host,
        port=settings.db_port,
        db=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
        pool_min_size=settings.db_pool_min_size,
        pool_max_size=settings.db_pool_max_size,
    )

    store_raw = MinioStore(
        endpoint=settings.s3_endpoint,
        access_key=settings.minio_root_user,
        secret_key=settings.minio_root_password,
        bucket=settings.s3_bucket,
    )
    store_canonical = MinioStore(
        endpoint=settings.s3_endpoint,
        access_key=settings.minio_root_user,
        secret_key=settings.minio_root_password,
        bucket=settings.s3_canonical_bucket,
    )
    qdrant_health = QdrantClient(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key,
        timeout=settings.qdrant_health_timeout,
    )
    qdr = QdrantIndex(
        url=settings.qdrant_url,
        collection=settings.qdrant_collection,
        dim=settings.embedding_dim,
        distance=settings.qdrant_distance,
    )

    ingestion = IngestionService(
        db,
        store_raw,
        tenant_id=settings.tenant_id,
        logger=jlog,
        allowed_mime_prefixes=settings.allowed_mime_prefixes,
        max_file_mb=settings.max_file_mb,
        max_files_per_request=settings.max_files_per_request,
    )
    jlog(
        "info",
        "ingest-config",
        max_files_per_request=settings.max_files_per_request,
        max_file_mb=settings.max_file_mb,
        allowed_mime_prefixes=settings.allowed_mime_prefixes,
    )

    normalization = NormalizationService(
        db,
        store_raw,
        store_canonical,
        tenant_id=settings.tenant_id,
        logger=jlog,
        canonical_bucket=settings.s3_canonical_bucket,
    )
    extraction = ExtractionService(
        db,
        store_canonical,
        tenant_id=settings.tenant_id,
        logger=jlog,
        canonical_bucket=settings.s3_canonical_bucket,
    )
    chunking = ChunkingService(
        db,
        tenant_id=settings.tenant_id,
        logger=jlog,
        target_tokens=settings.chunk_target_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
        max_chunks_per_doc=settings.max_chunks_per_doc,
    )
    graph = KnowledgeGraphService(db, tenant_id=settings.tenant_id, logger=jlog)
    embedding_engine = EmbeddingEngine(logger=jlog)
    embedding = EmbeddingService(
        db,
        qdr,
        tenant_id=settings.tenant_id,
        logger=jlog,
        engine=embedding_engine,
    )
    pipeline = PipelineOrchestrator(
        db,
        normalization,
        extraction,
        chunking,
        embedding,
        graph,
        logger=jlog,
    )
    retrieval = RetrievalService(
        db,
        qdr,
        tenant_id=settings.tenant_id,
        logger=jlog,
        engine=embedding_engine,
    )
    query_router = QueryRouter(logger=jlog)
    generation = GenerationService(
        db,
        retrieval,
        tenant_id=settings.tenant_id,
        logger=jlog,
        router=query_router,
    )
    structured = StructuredIndexerService(db, tenant_id=settings.tenant_id, logger=jlog)
    worker = TaskQueueWorker(db, logger=jlog, pipeline=pipeline)

    return AppServices(
        db=db,
        store_raw=store_raw,
        store_canonical=store_canonical,
        store=store_raw,
        qdrant_health=qdrant_health,
        qdr=qdr,
        embedding_engine=embedding_engine,
        ingestion=ingestion,
        normalization=normalization,
        extraction=extraction,
        chunking=chunking,
        graph=graph,
        embedding=embedding,
        pipeline=pipeline,
        retrieval=retrieval,
        query_router=query_router,
        generation=generation,
        structured=structured,
        worker=worker,
        tenant_id=settings.tenant_id,
        log=jlog,
    )


def configure_cors(app: FastAPI) -> None:
    cors_env = settings.cors_allow_origins
    allow_origins = ["*"] if not cors_env else [o.strip() for o in cors_env.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def mount_static_ui(app: FastAPI) -> None:
    ui_dir = Path(__file__).resolve().parent / "ui"
    assets_dir = ui_dir / "assets"
    if ui_dir.is_dir():
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir), html=False), name="assets")

        @app.get("/", include_in_schema=False)
        def ui_index():
            idx = ui_dir / "index.html"
            if idx.is_file():
                return FileResponse(idx)
            return {"ok": True, "message": "UI build not found", "path": str(ui_dir)}

        @app.get("/favicon.png", include_in_schema=False)
        def ui_favicon():
            fav = ui_dir / "favicon.png"
            if fav.is_file():
                return FileResponse(fav)
            asset_fav = assets_dir / "favicon.png"
            return FileResponse(asset_fav) if asset_fav.exists() else None
    else:
        jlog("warn", "ui-dir-missing", ui_dir=str(ui_dir))


def register_healthz(app: FastAPI, services: AppServices) -> None:
    last_health: dict[str, Any] | None = None

    @app.get("/healthz")
    def healthz():
        nonlocal last_health
        now = time.time()
        if last_health and (now - last_health.get("ts", 0)) < settings.healthz_ttl_seconds:
            return last_health.get("payload", {})

        ok_db = ok_minio = ok_qdrant = False
        try:
            ok_db = services.db.ping()
        except Exception as exc:
            jlog("error", "db-health-fail", error=str(exc))
        try:
            ok_minio = services.store.ping()
        except Exception as exc:
            jlog("error", "minio-health-fail", error=str(exc))
        try:
            services.qdrant_health.get_collections()
            ok_qdrant = True
        except Exception as exc:
            jlog("error", "qdrant-health-fail", error=str(exc))

        payload = {
            "ok": bool(ok_db and ok_minio and ok_qdrant),
            "services": {"db": ok_db, "minio": ok_minio, "qdrant": ok_qdrant},
            "version": settings.app_version,
            "env": settings.app_env,
            "collection": settings.qdrant_collection,
            "embedding_dim": settings.embedding_dim,
        }
        last_health = {"ts": now, "payload": payload}
        return payload


def register_routers(app: FastAPI, services: AppServices) -> None:
    # All API endpoints require a valid API key when IDP_API_KEY is configured.
    # `/`, `/favicon.png`, `/assets/*`, and `/healthz` are intentionally exempt
    # so the SPA can boot and orchestration probes can run without credentials.
    auth = [Depends(get_api_key)]

    app.include_router(create_search_router(services.retrieval), dependencies=auth)
    app.include_router(create_route_router(services.query_router), dependencies=auth)
    app.include_router(create_answer_router(services.generation), dependencies=auth)
    app.include_router(create_structured_router(services.db, services.structured), dependencies=auth)
    app.include_router(create_ui_router(services.db, services.tenant_id, services.qdr), dependencies=auth)
    app.include_router(create_jobs_router(services.db), dependencies=auth)
    app.include_router(create_metrics_router(services.db), dependencies=auth)
    app.include_router(
        create_admin_router(
            services.db,
            services.tenant_id,
            services.store_raw,
            services.store_canonical,
            services.qdr,
        ),
        dependencies=auth,
    )
    app.include_router(create_dashboard_router(services.db, services.tenant_id), dependencies=auth)
    app.include_router(create_feedback_router(services.db, services.tenant_id), dependencies=auth)
    app.include_router(create_smart_ingest_router(services.db, services.ingestion), dependencies=auth)
    app.include_router(create_normalize_router(services.db, services.normalization), dependencies=auth)
    app.include_router(create_extract_router(services.db, services.extraction), dependencies=auth)
    app.include_router(create_chunk_router(services.db, services.chunking), dependencies=auth)
    app.include_router(create_embed_router(services.db, services.chunking, services.embedding), dependencies=auth)
    app.include_router(
        create_pipeline_router(
            services.db,
            services.ingestion,
            services.generation,
            services.pipeline,
        ),
        dependencies=auth,
    )
    # OpenAI compat router already declares its own auth dependency; harmless to keep.
    app.include_router(create_openai_router(services.generation))


def create_app() -> FastAPI:
    services = create_services()
    app = FastAPI(title="RAG MVP", version=settings.app_version, lifespan=lifespan)
    app.state.services = services
    configure_cors(app)
    mount_static_ui(app)
    register_healthz(app, services)
    register_routers(app, services)
    return app
