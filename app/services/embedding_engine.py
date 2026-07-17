from __future__ import annotations

import math
from typing import Callable, List, Optional

from core.config import settings

try:
    from openai import OpenAI  # type: ignore

    _HAS_OPENAI = True
except Exception:  # pragma: no cover
    OpenAI = None  # type: ignore
    _HAS_OPENAI = False

try:
    from sentence_transformers import SentenceTransformer  # type: ignore

    _HAS_ST = True
except Exception:  # pragma: no cover
    SentenceTransformer = None  # type: ignore
    _HAS_ST = False


class EmbeddingEngine:
    """A single embedding engine shared by ingestion and retrieval.

    Choosing the engine in one place removes the possibility that documents are
    embedded with model X while queries are embedded with model Y (which would
    silently destroy retrieval quality).

    Resolution order:
        1. OpenAI (settings.embed_model) when OPENAI_API_KEY is configured.
        2. SentenceTransformer (settings.embed_local_model) if installed.
        3. Hash-based fallback — only allowed in dev/test/local environments.
    """

    def __init__(self, *, logger: Optional[Callable[..., None]] = None):
        self.log = logger or (lambda *a, **kw: None)
        self.engine: str = "unavailable"
        self.dim: int = int(settings.embedding_dim)
        self.model_name: str = ""

        self._openai_client = None
        self._local_encoder = None

        if _HAS_OPENAI and settings.openai_api_key:
            try:
                self._openai_client = OpenAI(api_key=settings.openai_api_key)
                self.engine = "openai"
                self.model_name = settings.embed_model
                self.log("info", "embedding-engine-ready", engine=self.engine, model=self.model_name, dim=self.dim)
                return
            except Exception as exc:
                self.log("warn", "openai-embed-init-fail", reason=str(exc))
                self._openai_client = None

        if _HAS_ST:
            try:
                self._local_encoder = SentenceTransformer(settings.embed_local_model)
                probe = self._local_encoder.encode(["probe"], normalize_embeddings=True)[0]
                self.dim = len(probe)
                self.engine = "local"
                self.model_name = settings.embed_local_model
                self.log("info", "embedding-engine-ready", engine=self.engine, model=self.model_name, dim=self.dim)
                return
            except Exception as exc:
                self.log("warn", "local-embed-init-fail", reason=str(exc))
                self._local_encoder = None

        # Hash fallback is intentionally limited to dev so we never silently
        # ship a model mismatch into production.
        if settings.app_env in ("dev", "test", "local"):
            self.engine = "hash"
            self.model_name = "hash-fallback"
            self.log("warn", "embedding-engine-hash-fallback", env=settings.app_env, dim=self.dim)
            return

        # In all other environments leave the engine as "unavailable"; callers
        # must check `is_ready` and surface a clear error.
        self.log("error", "embedding-engine-unavailable", env=settings.app_env)

    @property
    def is_ready(self) -> bool:
        return self.engine in ("openai", "local", "hash")

    def encode_batch(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        if self.engine == "openai" and self._openai_client is not None:
            resp = self._openai_client.embeddings.create(model=self.model_name, input=texts)
            return [list(d.embedding) for d in resp.data]
        if self.engine == "local" and self._local_encoder is not None:
            vecs = self._local_encoder.encode(texts, normalize_embeddings=True)
            return [list(map(float, v)) for v in vecs]
        if self.engine == "hash":
            return [self._hash_vector(t) for t in texts]
        raise RuntimeError("embedding_engine_unavailable")

    def encode_one(self, text: str) -> List[float]:
        return self.encode_batch([text or ""])[0]

    def _hash_vector(self, text: str) -> List[float]:
        vec = [0.0] * self.dim
        for tok in (text or "").split():
            idx = abs(hash(tok)) % self.dim
            vec[idx] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]
