"""Provider-independent embedding orchestration for memories and queries."""

from __future__ import annotations

import hashlib

from repomind.embeddings.base import EmbeddingProvider, EmbeddingResult
from repomind.schemas.enums import EmbeddingTaskType


def build_embedding_text(
    *,
    title: str,
    memory_type: str,
    content: str,
    tags: list[str] | None = None,
    source_references: list[str] | None = None,
) -> str:
    """Construct canonical embedding input text from memory title, type, content, and metadata."""
    parts = [
        f"Title: {title.strip()}",
        f"Type: {memory_type.strip()}",
    ]
    cleaned_tags = [t.strip() for t in (tags or []) if t and t.strip()]
    if cleaned_tags:
        parts.append(f"Tags: {', '.join(cleaned_tags)}")
    cleaned_refs = [r.strip() for r in (source_references or []) if r and r.strip()]
    if cleaned_refs:
        parts.append(f"References: {', '.join(cleaned_refs)}")
    parts.append("")
    parts.append(content.strip())
    return "\n".join(parts)


def compute_content_hash(text: str) -> str:
    """Compute a deterministic SHA-256 digest of the canonical embedding text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class EmbeddingService:
    """Generates document and query embeddings without exposing provider specifics."""

    def __init__(self, provider: EmbeddingProvider) -> None:
        self._provider = provider

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name

    @property
    def model_name(self) -> str:
        return self._provider.model_name

    @property
    def dimensions(self) -> int:
        return self._provider.dimensions

    async def generate_document_embedding(
        self,
        *,
        title: str,
        memory_type: str,
        content: str,
        tags: list[str] | None = None,
        source_references: list[str] | None = None,
    ) -> tuple[str, EmbeddingResult]:
        """Generate a RETRIEVAL_DOCUMENT embedding and return (content_hash, EmbeddingResult)."""
        text = build_embedding_text(
            title=title,
            memory_type=memory_type,
            content=content,
            tags=tags,
            source_references=source_references,
        )
        content_hash = compute_content_hash(text)
        result = await self._provider.embed(
            text,
            task_type=EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        )
        return content_hash, result

    async def generate_query_embedding(self, query: str) -> EmbeddingResult:
        """Generate a RETRIEVAL_QUERY embedding for semantic search."""
        return await self._provider.embed(
            query,
            task_type=EmbeddingTaskType.RETRIEVAL_QUERY,
        )
