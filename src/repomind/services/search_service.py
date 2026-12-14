"""Semantic search service orchestrating query embedding and pgvector retrieval."""

from __future__ import annotations

from typing import Protocol

from repomind.models.memory import Memory
from repomind.schemas.memory import MemoryResponse
from repomind.schemas.search import (
    SemanticSearchRequest,
    SemanticSearchResponse,
    SemanticSearchResultItem,
)
from repomind.services.embedding_service import EmbeddingService


class SearchRepositoryProtocol(Protocol):
    """Repository interface for semantic vector retrieval."""

    async def search_semantic(
        self,
        *,
        repository_id: str,
        query_vector: list[float],
        embedding_provider: str,
        embedding_model: str,
        filters: SemanticSearchRequest,
    ) -> list[tuple[Memory, float]]: ...


class SemanticSearchService:
    """Performs semantic memory retrieval using query embeddings and cosine similarity."""

    def __init__(
        self,
        repository: SearchRepositoryProtocol,
        embedding_service: EmbeddingService,
    ) -> None:
        self._repo = repository
        self._embedding_service = embedding_service

    async def search(self, request: SemanticSearchRequest) -> SemanticSearchResponse:
        """Embed the query and retrieve matching memories from the repository."""
        query_embedding = await self._embedding_service.generate_query_embedding(request.query)
        rows = await self._repo.search_semantic(
            repository_id=request.repository_id,
            query_vector=query_embedding.vector,
            embedding_provider=query_embedding.provider,
            embedding_model=query_embedding.model,
            filters=request,
        )
        items = [
            SemanticSearchResultItem(
                memory=MemoryResponse.model_validate(memory),
                similarity=score,
            )
            for memory, score in rows
        ]
        return SemanticSearchResponse(
            query=request.query,
            repository_id=request.repository_id,
            total=len(items),
            results=items,
        )
