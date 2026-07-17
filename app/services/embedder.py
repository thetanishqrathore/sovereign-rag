from __future__ import annotations
import time
from typing import Any, Dict, List, Optional

import backoff

from infra.db import DBClient
from core.interfaces import VectorStore
from core.config import settings
from services.embedding_engine import EmbeddingEngine

BATCH = settings.embed_batch_size


class EmbeddingService:
    def __init__(
        self,
        db: DBClient,
        qd: VectorStore,
        *,
        tenant_id: str,
        logger,
        engine: EmbeddingEngine,
    ):
        self.db = db
        self.qd = qd
        self.tenant_id = tenant_id
        self.log = logger
        self.engine = engine
        self.model = engine.model_name or settings.embed_model
        self.dim = engine.dim

    @backoff.on_exception(backoff.expo, Exception, max_tries=5, jitter=None)
    def _embed_batch(self, texts: List[str]) -> List[List[float]]:
        return self.engine.encode_batch(texts)

    def _payload_for_chunk(self, chunk: Dict[str, Any], *, doc_uri: Optional[str]) -> Dict[str, Any]:
        meta = chunk.get("meta") or {}
        return {
            "tenant_id": self.tenant_id,
            "doc_id": str(chunk["doc_id"]),
            "chunk_id": str(chunk["chunk_id"]),
            "plan_id": str(chunk["plan_id"]),
            "page_start": int(chunk["page_start"]),
            "page_end": int(chunk["page_end"]),
            "span_start": int(chunk["span_start"]),
            "span_end": int(chunk["span_end"]),
            "types": meta.get("types", []),
            "source_block_ids": meta.get("source_block_ids", []),
            "context_headers": meta.get("context_headers", []),
            "uri": doc_uri,
            "checksum": str(chunk.get("checksum") or ""),
            "model": self.model,
        }

    def run_one(self, doc_id: str, *, plan_id: Optional[str] = None) -> Dict[str, Any]:
        t0 = time.time()

        # ensure collection
        self.qd.ensure_collection()

        # Engine is shared with the retrieval path so query and document vectors
        # always live in the same semantic space.
        if not self.engine.is_ready:
            self.db.insert_event(self.tenant_id, stage="EMBEDDED", status="FAIL",
                                 details={"event": "EMBED_ENGINE_UNAVAILABLE"}, doc_id=doc_id)
            raise RuntimeError("embedding_engine_unavailable")

        engine_name = self.engine.engine
        expected_dim = self.engine.dim

        # Sanity: embedding dim must match index dim. We refuse to silently
        # downgrade because docs+queries must agree on dimensionality.
        if expected_dim != self.qd.dim:
            try:
                self.db.insert_event(self.tenant_id, stage="EMBEDDED", status="FAIL",
                                     details={"event": "EMBED_DIM_MISMATCH",
                                              "engine": engine_name,
                                              "embed_dim": expected_dim,
                                              "index_dim": self.qd.dim}, doc_id=doc_id)
            except Exception:
                pass
            raise RuntimeError(f"embedding_dim_mismatch: embed={expected_dim} index={self.qd.dim}")

        # Quality/Performance: Boost batch size for OpenAI specifically.
        current_batch = 500 if engine_name == "openai" else BATCH

        if engine_name == "hash":
            try:
                self.db.insert_event(self.tenant_id, stage="EMBEDDED", status="WARN",
                                     details={"event": "EMBED_FALLBACK_HASH"}, doc_id=doc_id)
            except Exception:
                pass

        # gather chunks
        chunks = self.db.fetch_chunks_for_doc(doc_id)
        if not chunks:
            self.db.insert_event(self.tenant_id, stage="EMBEDDED", status="FAIL",
                                 details={"event":"EMBEDDED_FAIL","reason":"no_chunks"}, doc_id=doc_id)
            raise RuntimeError("no_chunks")

        # opt: use latest plan
        if plan_id is None:
            plan_row = self.db.fetch_latest_plan_for_doc(doc_id)
            plan_id = plan_row["plan_id"] if plan_row else None

        # get doc URI (for payload)
        dmeta = self.db.fetch_document_meta(doc_id)
        doc_uri = dmeta["uri"] if isinstance(dmeta, dict) else (dmeta[0] if dmeta else None)

        # Incremental upsert: compute deltas via checksum
        # Fetch existing points for this doc (chunk_id -> checksum)
        try:
            existing = self.qd.get_existing_checksums(doc_id)
        except Exception as e:
            self.log("warn", "qdrant-scroll-fail", reason=str(e))
            existing = {}

        # batch embed + upsert
        def build_embed_text(c: Dict[str, Any]) -> str:
            meta = c.get("meta") or {}
            types = meta.get("types", [])
            prefix_parts = []
            if "table" in types:
                rows = meta.get("rows")
                cols = meta.get("cols")
                prefix_parts.append(f"[table rows={rows} cols={cols}]")
            elif "list" in types:
                prefix_parts.append("[list]")
            headers = meta.get("context_headers") or []
            if headers:
                prefix_parts.append(" / ".join(headers))
            prefix = ""
            if prefix_parts:
                prefix = " ".join([p for p in prefix_parts if p]).strip()
                if prefix:
                    prefix = prefix + "\n\n"
            return (prefix + (c.get("text") or "")).strip()

        # Plan changes
        by_id = {str(c["chunk_id"]): c for c in chunks}
        need_ids = [cid for cid, c in ((str(c["chunk_id"]), c) for c in chunks) if existing.get(cid) != str(c.get("checksum"))]
        stale_ids = [cid for cid in existing.keys() if cid not in by_id]
        need_chunks = [by_id[cid] for cid in need_ids]
        texts = [build_embed_text(c) for c in need_chunks]
        total = len(texts)
        upserted = 0

        for i in range(0, total, current_batch):
            batch_texts = texts[i:i+current_batch]
            try:
                vectors = self._embed_batch(batch_texts)
            except Exception as e:
                # Critical failure: Do not silently fallback to hash in production.
                # Propagate error so doc status becomes ERROR.
                self.db.insert_event(self.tenant_id, stage="EMBEDDED", status="FAIL",
                                     details={"event":"EMBED_BATCH_FAIL", "error": str(e)}, doc_id=doc_id)
                raise

            pts = []
            for j, vec in enumerate(vectors):
                c = need_chunks[i+j]
                # safety: trim unexpected dims
                if len(vec) != expected_dim:
                    # rare; skip to avoid corrupt collection
                    continue
                pts.append({
                    "id": str(c["chunk_id"]),
                    "vector": vec,
                    "payload": self._payload_for_chunk(c, doc_uri=doc_uri),
                })

            if pts:
                self.qd.upsert_points(pts)
                upserted += len(pts)

        # Delete stale points
        if stale_ids:
            try:
                self.qd.delete_points(stale_ids)
            except Exception as e:
                self.log("warn", "qdrant-delete-stale-fail", reason=str(e))

        dt = int((time.time() - t0) * 1000)
        status = "OK"
        self.db.insert_event(self.tenant_id, stage="EMBEDDED", status=status, details={
            "event": "EMBEDDED_OK", "doc_id": doc_id, "plan_id": plan_id,
            "count": upserted, "engine": engine_name, "model": (self.model if engine_name=="openai" else (settings.embed_local_model if engine_name=="local" else "hash")),
            "collection": self.qd.collection, "latency_ms": dt
        }, doc_id=doc_id)
        self.log("info", "embedded", doc_id=doc_id, plan_id=plan_id, count=upserted,
                 model=self.model, collection=self.qd.collection, latency_ms=dt)
        return {"doc_id": doc_id, "embedded": upserted, "model": self.model, "collection": self.qd.collection}
