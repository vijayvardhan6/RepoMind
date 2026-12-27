"""Persistent query embedding cache for reproducible, low-cost evaluation runs."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from repomind.embeddings.base import EmbeddingProvider, EmbeddingResult
from repomind.schemas.enums import EmbeddingTaskType


class CachedEmbeddingProvider:
    """Wraps an EmbeddingProvider with a deterministic JSON-backed query embedding cache.

    Cache keys incorporate (provider_name, model_name, dimensions, task_type, text)
    so switching models or dimensions never serves stale vectors.
    """

    def __init__(
        self,
        provider: EmbeddingProvider | None,
        cache_path: Path,
        *,
        provider_name: str | None = None,
        model_name: str | None = None,
        dimensions: int | None = None,
    ) -> None:
        self._provider = provider
        self._cache_path = cache_path
        self._provider_name = provider_name or (provider.provider_name if provider else "cached")
        self._model_name = model_name or (provider.model_name if provider else "unknown")
        self._dimensions = dimensions or (provider.dimensions if provider else 0)
        self._data: dict[str, list[float]] = {}
        self._dirty = False
        self.hits = 0
        self.misses = 0
        self._load()

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _make_key(self, text: str, task_type: EmbeddingTaskType) -> str:
        payload = (
            f"{self._provider_name}|{self._model_name}|{self._dimensions}|"
            f"{task_type.value}|{text}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _load(self) -> None:
        if self._cache_path.exists():
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw

    def save(self) -> None:
        """Flush cached embeddings to disk if any new entries were added."""
        if not self._dirty:
            return
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._cache_path.write_text(json.dumps(self._data), encoding="utf-8")
        self._dirty = False

    async def embed(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_QUERY,
    ) -> EmbeddingResult:
        """Return a cached embedding vector or call the underlying provider and cache it."""
        key = self._make_key(text, task_type)
        cached = self._data.get(key)
        if cached is not None:
            self.hits += 1
            return EmbeddingResult(
                vector=cached,
                provider=self._provider_name,
                model=self._model_name,
                dimensions=len(cached),
            )

        if self._provider is None:
            raise RuntimeError(
                f"Embedding cache miss for key={key[:12]} and no live provider configured."
            )

        self.misses += 1
        result = await self._provider.embed(text, task_type=task_type)
        self._data[key] = result.vector
        self._dirty = True
        return result
