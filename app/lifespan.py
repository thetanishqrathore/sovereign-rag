from __future__ import annotations

import time
from contextlib import asynccontextmanager

from core.config import settings


@asynccontextmanager
async def lifespan(app):
    services = app.state.services
    log = services.log
    t0 = time.time()

    if not settings.idp_api_key:
        log("warn", "auth-open-mode", message="IDP_API_KEY is not set; API key auth is disabled")

    try:
        services.db.init_schema()
        try:
            services.db.ensure_perf_indexes()
        except Exception as exc:
            log("warn", "ensure-perf-indexes-failed", error=str(exc))
    except Exception as exc:
        log("error", "db-init-failed", error=str(exc))

    try:
        services.store_raw.ensure_bucket()
        services.store_canonical.ensure_bucket()
    except Exception as exc:
        log("error", "minio-init-failed", error=str(exc))

    try:
        services.qdr.ensure_collection()
    except Exception as exc:
        log("warn", "qdrant-ensure-collection-failed", error=str(exc))

    try:
        services.db.insert_event(
            services.tenant_id,
            stage="SYSTEM",
            status="INFO",
            details={
                "event": "SYSTEM_STARTUP",
                "app_env": settings.app_env,
                "app_version": settings.app_version,
                "region": settings.region,
                "services": {"db": True, "minio": True, "qdrant": True},
            },
            doc_id=None,
        )
    except Exception as exc:
        log("warn", "startup-event-failed", error=str(exc))

    log(
        "info",
        "system-startup",
        app_env=settings.app_env,
        app_version=settings.app_version,
        region=settings.region,
        latency_ms=int((time.time() - t0) * 1000),
    )

    try:
        services.worker.start()
    except Exception as exc:
        log("error", "worker-start-failed", error=str(exc))

    try:
        yield
    finally:
        try:
            services.worker.stop()
        except Exception:
            pass
        try:
            services.db.close()
        except Exception:
            pass
