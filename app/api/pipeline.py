from __future__ import annotations
from typing import List, Optional

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Body
from fastapi import status
from fastapi.concurrency import run_in_threadpool
from infra.db import DBClient
from services.ingestion import IngestionService
from services.generation import GenerationService
from services.pipeline_orchestrator import PipelineOrchestrator


def create_pipeline_router(
    db: DBClient,
    ingest: IngestionService,
    gen: GenerationService,
    pipeline: PipelineOrchestrator,
) -> APIRouter:
    r = APIRouter(prefix="/pipeline", tags=["pipeline"])

    @r.post("/ingest_index")
    async def ingest_index(
        files: List[UploadFile] = File(...),
        source_uri: Optional[str] = Form(None),
        source: Optional[str] = Form(None),
        async_process: bool = Form(True),
    ):
        res = await run_in_threadpool(ingest.store_many, files, source_uri=source_uri, source=source)
        out = []
        doc_ids: List[str] = []
        for item in res:
            if item.state != "STORED" or not item.doc_id:
                out.append({"doc_id": item.doc_id, "status": item.state, "warnings": item.warnings})
                continue
            doc_ids.append(item.doc_id)

        if async_process:
            job_id = None
            if doc_ids:
                payload = {"doc_ids": doc_ids, "source_uri": source_uri, "source": source}
                job_id = db.insert_job(job_type="INGEST_INDEX", payload=payload, status="PENDING")
            out.extend({"doc_id": did, "status": "QUEUED", "job_id": job_id} for did in doc_ids)
            return {"results": out, "job_id": job_id}

        for did in doc_ids:
            try:
                out.append(await run_in_threadpool(
                    pipeline.run,
                    did,
                    event_ok="PIPELINE_SYNC_OK",
                    event_fail="PIPELINE_SYNC_FAIL",
                ))
            except Exception as exc:
                out.append({"doc_id": did, "status": "FAIL", "error": str(exc)})
        return {"results": out}

    @r.post("/ingest_answer")
    async def ingest_answer(
        q: str = Form(...),
        k: int = Form(8),
        files: List[UploadFile] = File(...),
        source_uri: Optional[str] = Form(None),
        source: Optional[str] = Form(None),
    ):
        if not q or not q.strip():
            raise HTTPException(status_code=400, detail="empty_query")
        idx = await ingest_index(files=files, source_uri=source_uri, source=source, async_process=False)  # type: ignore
        # collect doc_ids that were successfully processed
        processed = [r.get("doc_id") for r in idx.get("results", []) if r.get("status") == "OK" and r.get("doc_id")]
        # answer over these docs only (filters)
        filters = {"doc_ids": processed} if processed else {}
        ans = await run_in_threadpool(gen.answer, q=q, k=k, filters=filters)
        return {"index": idx, "answer": ans}

    @r.post("/ingest_job", status_code=status.HTTP_202_ACCEPTED)
    async def ingest_job(
        files: List[UploadFile] = File(...),
        source_uri: Optional[str] = Form(None),
        source: Optional[str] = Form(None),
    ):
        # Store files synchronously (threadpool) to get doc_ids fast
        res = await run_in_threadpool(ingest.store_many, files, source_uri=source_uri, source=source)
        doc_ids = [it.doc_id for it in res if getattr(it, 'doc_id', None)]
        # Create job
        payload = {"doc_ids": doc_ids, "source_uri": source_uri, "source": source}
        job_id = db.insert_job(job_type="INGEST_INDEX", payload=payload, status="PENDING")

        return {"job_id": job_id, "accepted": True, "doc_ids": doc_ids}

    return r


def create_smart_ingest_router(
    db: DBClient,
    ingest: IngestionService,
) -> APIRouter:
    """
    Root-level router for 'smart' ingestion that triggers the full pipeline.
    Replaces the basic storage-only endpoints.
    """
    r = APIRouter(prefix="", tags=["ingestion-smart"])

    @r.post("/ingest")
    async def smart_ingest(
        files: List[UploadFile] = File(...),
        source_uri: Optional[str] = Form(None),
        source: Optional[str] = Form(None),
    ):
        res = await run_in_threadpool(ingest.store_many, files, source_uri=source_uri, source=source)
        out = []
        doc_ids: List[str] = []
        for item in res:
            if item.state != "STORED" or not item.doc_id:
                out.append({"doc_id": item.doc_id, "status": item.state, "warnings": item.warnings})
                continue
            doc_ids.append(item.doc_id)
        job_id = None
        if doc_ids:
            payload = {"doc_ids": doc_ids, "source_uri": source_uri, "source": source}
            job_id = db.insert_job(job_type="INGEST_INDEX", payload=payload, status="PENDING")
            out.extend({"doc_id": did, "status": "QUEUED", "job_id": job_id} for did in doc_ids)
        return {"results": out, "job_id": job_id}

    @r.post("/ingest/url")
    async def smart_ingest_url(
        url: str = Body(..., embed=True),
        source: Optional[str] = Body(None, embed=True),
    ):
        item = await run_in_threadpool(ingest.ingest_from_url, url, source)
        if item.state != "STORED" or not item.doc_id:
            return {"results": [{"doc_id": item.doc_id, "status": item.state, "warnings": item.warnings}]}
        payload = {"doc_ids": [item.doc_id], "source_uri": url, "source": source or "url_ingest"}
        job_id = db.insert_job(job_type="INGEST_INDEX", payload=payload, status="PENDING")
        return {"results": [{"doc_id": item.doc_id, "status": "QUEUED", "job_id": job_id}], "job_id": job_id}

    return r
