"""Golden-set loading and validation.

A golden set is a JSONL file, one :class:`EvalCase` per line. Only ``query``
plus at least one form of ground truth (relevant chunk/doc ids or expected
facts) is required, so partial sets are still useful while you build coverage.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator


@dataclass(frozen=True)
class EvalCase:
    """A single labelled evaluation example."""

    id: str
    query: str
    relevant_chunk_ids: tuple[str, ...] = ()
    relevant_doc_ids: tuple[str, ...] = ()
    expected_facts: tuple[str, ...] = ()
    expected_answer: str | None = None
    filters: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.query or not str(self.query).strip():
            raise ValueError(f"eval case {self.id!r} has an empty query")
        if not (self.relevant_chunk_ids or self.relevant_doc_ids or self.expected_facts):
            raise ValueError(
                f"eval case {self.id!r} has no ground truth "
                "(need relevant_chunk_ids, relevant_doc_ids, or expected_facts)"
            )

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, fallback_id: str) -> "EvalCase":
        def _strs(key: str) -> tuple[str, ...]:
            val = raw.get(key) or []
            if isinstance(val, str):
                val = [val]
            return tuple(str(v) for v in val if str(v).strip())

        return cls(
            id=str(raw.get("id") or fallback_id),
            query=str(raw.get("query", "")),
            relevant_chunk_ids=_strs("relevant_chunk_ids"),
            relevant_doc_ids=_strs("relevant_doc_ids"),
            expected_facts=_strs("expected_facts"),
            expected_answer=(str(raw["expected_answer"]) if raw.get("expected_answer") else None),
            filters=dict(raw.get("filters") or {}),
            tags=_strs("tags"),
        )


def iter_dataset(path: str | Path) -> Iterator[EvalCase]:
    """Yield :class:`EvalCase` objects from a JSONL file, skipping blanks/comments."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"golden set not found: {p}")
    with p.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{p}:{lineno}: invalid JSON: {exc}") from exc
            yield EvalCase.from_dict(raw, fallback_id=f"{p.stem}:{lineno}")


def load_dataset(path: str | Path) -> list[EvalCase]:
    """Eagerly load and validate every case in a golden set."""
    return list(iter_dataset(path))
