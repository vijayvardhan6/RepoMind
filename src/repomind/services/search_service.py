"""Semantic search service orchestrating query analysis, embedding, and hybrid retrieval."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from repomind.models.memory import Memory
from repomind.schemas.memory import MemoryResponse
from repomind.schemas.search import (
    SemanticSearchRequest,
    SemanticSearchResponse,
    SemanticSearchResultItem,
)
from repomind.services.embedding_service import EmbeddingService
from repomind.services.query_analysis import QueryAnalysis, analyze_query
from repomind.services.ranking import (
    RerankerProtocol,
    RetrievalConfig,
    count_exact_identifier_matches,
    create_reranker,
    mmr_select,
)


class SearchRepositoryProtocol(Protocol):
    """Repository interface for hybrid semantic and metadata retrieval."""

    async def search_semantic(
        self,
        *,
        repository_id: str,
        query_vector: list[float],
        embedding_provider: str,
        embedding_model: str,
        filters: SemanticSearchRequest,
        query_analysis: QueryAnalysis | None = None,
    ) -> list[tuple[Memory, float]]: ...

    async def find_related_memories(
        self,
        *,
        repository_id: str,
        seed_memories: list[Memory],
        exclude_ids: set[UUID],
        limit: int = 5,
        include_superseded: bool = False,
    ) -> list[tuple[Memory, float]]: ...


def _build_match_reasons(memory: Memory, analysis: QueryAnalysis) -> list[str]:
    reasons = ["semantic"]
    if analysis.is_historical:
        if memory.memory_type == "decision":
            reasons.append("decision_rationale")
        elif analysis.prefers_issues and memory.memory_type in {
            "incident",
            "pitfall",
            "constraint",
        }:
            reasons.append("issue_limitation")
    if analysis.external_refs and any(
        any(
            r in (ref.external_id or "").lower() or r in (ref.url or "").lower()
            for r in analysis.external_refs
        )
        for ref in (memory.source_references or [])
    ):
        reasons.append("provenance_ref")
    if analysis.identifiers:
        text_blob = f"{memory.title}\n{memory.content}\n{' '.join(memory.tags or [])}"
        if count_exact_identifier_matches(text_blob, analysis.identifiers) > 0:
            reasons.append("exact_identifier")
    kw_set = set(analysis.keywords)
    tag_tokens = {
        part
        for t in (memory.tags or [])
        for part in t.lower().replace("-", "_").split("_")
        if part
    }
    if kw_set & tag_tokens:
        reasons.append("tag_overlap")
    return reasons


class SemanticSearchService:
    """Performs hybrid semantic, full-text, and related-memory retrieval."""

    def __init__(
        self,
        repository: SearchRepositoryProtocol,
        embedding_service: EmbeddingService,
        *,
        retrieval_config: RetrievalConfig | None = None,
        reranker: RerankerProtocol | None = None,
    ) -> None:
        self._repo = repository
        self._embedding_service = embedding_service
        self._config = retrieval_config or RetrievalConfig()
        self._reranker = reranker if reranker is not None else create_reranker(self._config)

    async def search(self, request: SemanticSearchRequest) -> SemanticSearchResponse:
        """Analyze and embed the query, retrieve matching memories, and surface related context."""
        analysis = analyze_query(request.query)
        query_embedding = await self._embedding_service.generate_query_embedding(
            analysis.expanded_query
        )

        # Retrieve a wider candidate pool when reranking or MMR diversity is enabled
        candidate_k = request.top_k
        if self._reranker is not None:
            candidate_k = max(candidate_k, self._config.rerank_candidate_k)
        if self._config.mmr_enabled:
            candidate_k = max(candidate_k, self._config.mmr_candidate_k)

        repo_kwargs: dict[str, object] = {
            "repository_id": request.repository_id,
            "query_vector": query_embedding.vector,
            "embedding_provider": query_embedding.provider,
            "embedding_model": query_embedding.model,
            "filters": request,
            "query_analysis": analysis,
        }
        if candidate_k > request.top_k:
            repo_kwargs["limit_override"] = candidate_k

        rows = await self._repo.search_semantic(**repo_kwargs)  # type: ignore[arg-type]

        extra_reasons: list[str] = []
        if self._reranker is not None and rows:
            rows = self._reranker.rerank(
                request.query,
                rows,
                top_k=max(request.top_k, self._config.mmr_candidate_k)
                if self._config.mmr_enabled
                else request.top_k,
                query_analysis=analysis,
            )
            extra_reasons.append("reranked")

        if self._config.mmr_enabled and rows:
            rows = mmr_select(
                rows,
                top_k=request.top_k,
                lambda_param=self._config.mmr_lambda,
            )
            extra_reasons.append("mmr_diverse")
        else:
            rows = rows[: request.top_k]

        items = [
            SemanticSearchResultItem(
                memory=MemoryResponse.model_validate(memory),
                similarity=score,
                match_reasons=[*_build_match_reasons(memory, analysis), *extra_reasons],
            )
            for memory, score in rows
        ]

        related_items: list[SemanticSearchResultItem] = []
        if rows and hasattr(self._repo, "find_related_memories"):
            seed_memories = [memory for memory, _ in rows[:3]]
            exclude_ids = {memory.id for memory, _ in rows}
            related_rows = await self._repo.find_related_memories(
                repository_id=request.repository_id,
                seed_memories=seed_memories,
                exclude_ids=exclude_ids,
                limit=min(request.top_k, 5),
                include_superseded=analysis.is_historical,
            )
            related_items = [
                SemanticSearchResultItem(
                    memory=MemoryResponse.model_validate(memory),
                    similarity=score,
                    match_reasons=["related_context"],
                )
                for memory, score in related_rows
            ]

        return SemanticSearchResponse(
            query=request.query,
            repository_id=request.repository_id,
            total=len(items),
            results=items,
            related_memories=related_items,
        )
