from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from core.config import settings
from infra.db import DBClient
from services.chunking import ChunkingService
from services.embedder import EmbeddingService
from services.extraction import ExtractionService
from services.graph import KnowledgeGraphService
from services.normalization import NormalizationService


class PipelineOrchestrator:
    """
    Single owner of the normalize -> extract -> chunk -> graph -> embed flow.
    API routes and background workers should call this instead of duplicating
    the stage sequence.
    """

    def __init__(
        self,
        db: DBClient,
        norm_service: NormalizationService,
        extract_service: ExtractionService,
        chunk_service: ChunkingService,
        embed_service: EmbeddingService,
        graph_service: KnowledgeGraphService,
        *,
        logger=None,
    ):
        self.db = db
        self.norm = norm_service
        self.extract = extract_service
        self.chunk = chunk_service
        self.embed = embed_service
        self.graph = graph_service
        self.log = logger

    _STAGE_ORDER = ("normalize", "extract", "chunk", "graph", "embed")

    def run(
        self,
        doc_id: str,
        *,
        job_id: Optional[str] = None,
        event_ok: str = "PIPELINE_OK",
        event_fail: str = "PIPELINE_FAIL",
    ) -> Dict[str, Any]:
        timings: Dict[str, int] = {}
        tenant_id = settings.tenant_id
        failed_stage: Optional[str] = None
        try:
            doc = self._fetch_document(doc_id)
            tenant_id = doc["tenant_id"]

            failed_stage = "normalize"
            t_stage = time.time()
            norm_res = self.norm.run_one(doc_id=doc_id, sha256=doc["sha256"], mime=doc["mime"])
            timings["normalize_ms"] = int((time.time() - t_stage) * 1000)

            failed_stage = "extract"
            t_stage = time.time()
            extract_res = self.extract.run_one(doc_id)
            timings["extract_ms"] = int((time.time() - t_stage) * 1000)

            failed_stage = "chunk"
            t_stage = time.time()
            chunk_res = self.chunk.run_one(doc_id)
            timings["chunk_ms"] = int((time.time() - t_stage) * 1000)

            failed_stage = "graph"
            t_stage = time.time()
            graph_res = self.graph.build(doc_id)
            timings["graph_ms"] = int((time.time() - t_stage) * 1000)

            failed_stage = "embed"
            t_stage = time.time()
            embed_res = self.embed.run_one(doc_id, plan_id=chunk_res.get("plan_id"))
            timings["embed_ms"] = int((time.time() - t_stage) * 1000)

            failed_stage = None

            self.db.insert_event(
                tenant_id,
                stage="PIPELINE",
                status="OK",
                details={"event": event_ok, "timings": timings, "job_id": job_id},
                doc_id=doc_id,
            )

            return {
                "doc_id": doc_id,
                "status": "OK",
                "normalize": norm_res,
                "extract": extract_res,
                "chunk": chunk_res,
                "graph": graph_res,
                "embed": embed_res,
                "timings": timings,
            }
        except Exception as exc:
            cleanup_summary: Dict[str, Any] = {}
            if failed_stage is not None:
                cleanup_summary = self._cleanup_after_failure(doc_id, failed_stage)
            try:
                self.db.insert_event(
                    tenant_id,
                    stage="PIPELINE",
                    status="FAIL",
                    details={
                        "event": event_fail,
                        "timings": timings,
                        "job_id": job_id,
                        "error": str(exc),
                        "failed_stage": failed_stage,
                        "cleanup": cleanup_summary,
                    },
                    doc_id=doc_id,
                )
            except Exception:
                pass
            try:
                self.db.update_document_state(doc_id, "FAILED")
            except Exception:
                pass
            if self.log:
                self.log(
                    "error",
                    "pipeline-run-failed",
                    doc_id=doc_id,
                    job_id=job_id,
                    failed_stage=failed_stage,
                    error=str(exc),
                    cleanup=cleanup_summary,
                )
            raise

    def _cleanup_after_failure(self, doc_id: str, failed_stage: str) -> Dict[str, Any]:
        """Best-effort cleanup of partial artifacts from the failed stage and
        anything downstream so that re-running the pipeline starts from a
        clean state for those stages. Earlier stages' outputs are preserved.
        """
        summary: Dict[str, Any] = {"failed_stage": failed_stage}
        try:
            idx = self._STAGE_ORDER.index(failed_stage)
        except ValueError:
            return summary
        downstream = set(self._STAGE_ORDER[idx:])

        if "embed" in downstream:
            try:
                self.embed.qd.delete_doc(doc_id)
                summary["qdrant_deleted"] = True
            except Exception as exc:
                summary["qdrant_delete_error"] = str(exc)

        if "graph" in downstream:
            try:
                self.db.replace_graph(doc_id, nodes=[], edges=[])
                summary["graph_cleared"] = True
            except Exception as exc:
                summary["graph_clear_error"] = str(exc)

        if "chunk" in downstream:
            try:
                deleted = self.db.delete_chunks_for_doc(doc_id)
                summary["chunks_deleted"] = int(deleted or 0)
            except Exception as exc:
                summary["chunk_delete_error"] = str(exc)

        if "extract" in downstream:
            try:
                deleted = self.db.delete_blocks_for_doc(doc_id)
                summary["blocks_deleted"] = int(deleted or 0)
            except Exception as exc:
                summary["block_delete_error"] = str(exc)

        # Normalization outputs (canonical_uri, manifests) are left in place;
        # re-running normalize will overwrite via ON CONFLICT DO UPDATE.
        return summary

    def run_many(
        self,
        doc_ids: List[str],
        *,
        job_id: Optional[str] = None,
        event_ok: str = "PIPELINE_JOB_OK",
        event_fail: str = "PIPELINE_JOB_FAIL",
        progress_callback=None,
    ) -> Dict[str, Any]:
        results: List[Dict[str, Any]] = []
        failures: List[Dict[str, str]] = []
        total = max(1, len(doc_ids))

        for i, doc_id in enumerate(doc_ids, start=1):
            try:
                results.append(self.run(doc_id, job_id=job_id, event_ok=event_ok, event_fail=event_fail))
            except Exception as exc:
                failures.append({"doc_id": doc_id, "error": str(exc)})
            if progress_callback:
                progress_callback(round((i / total) * 100.0, 2))

        return {"doc_ids": doc_ids, "results": results, "failures": failures}

    def _fetch_document(self, doc_id: str) -> Dict[str, str]:
        with self.db.conn.cursor() as cur:
            cur.execute(
                "SELECT tenant_id::text, sha256, mime FROM documents WHERE doc_id=%s::uuid LIMIT 1;",
                (doc_id,),
            )
            row = cur.fetchone()
        if not row:
            raise ValueError("document_not_found")
        if isinstance(row, dict):
            return {"tenant_id": str(row["tenant_id"]), "sha256": row["sha256"], "mime": row["mime"]}
        return {"tenant_id": str(row[0]), "sha256": row[1], "mime": row[2]}
