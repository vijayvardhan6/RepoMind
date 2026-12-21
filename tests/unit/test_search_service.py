"""Unit tests for hybrid search ranking, related memory discovery, and embedding text."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from repomind.embeddings.base import EmbeddingResult
from repomind.models.memory import Memory, MemorySourceReference
from repomind.repositories.memory_repo import _score_candidate
from repomind.schemas.enums import (
    EmbeddingTaskType,
    MemoryScope,
    MemoryStatus,
    MemoryType,
    SourceRefType,
)
from repomind.schemas.search import SemanticSearchRequest
from repomind.services.embedding_service import EmbeddingService, build_embedding_text
from repomind.services.query_analysis import analyze_query
from repomind.services.search_service import SemanticSearchService


def _make_memory(
    *,
    title: str,
    content: str,
    memory_type: MemoryType = MemoryType.CONSTRAINT,
    status: MemoryStatus = MemoryStatus.ACTIVE,
    tags: list[str] | None = None,
    ref_type: SourceRefType = SourceRefType.ISSUE,
    external_id: str | None = None,
) -> Memory:
    now = datetime.now(UTC)
    mem_id = uuid.uuid4()
    refs = []
    if external_id is not None:
        refs.append(
            MemorySourceReference(
                id=uuid.uuid4(),
                memory_id=mem_id,
                ref_type=ref_type.value,
                external_id=external_id,
                created_at=now,
                updated_at=now,
            )
        )
    return Memory(
        id=mem_id,
        repository_id="rq",
        title=title,
        content=content,
        memory_type=memory_type.value,
        scope=MemoryScope.REPOSITORY.value,
        status=status.value,
        confidence=0.95,
        tags=tags or [],
        scope_paths=[],
        extra_metadata={},
        created_by="test@repomind.dev",
        created_at=now,
        updated_at=now,
        source_references=refs,
    )


def test_score_candidate_boosts_decision_rationale_over_unrelated_constraint() -> None:
    analysis = analyze_query(
        "Why was the Redis timeout retry behavior implemented instead of terminating the worker?"
    )
    pr_2526 = _make_memory(
        title="Retry Redis operations on socket timeout instead of exiting worker",
        content=(
            "Original motivation: A socket timeout could cause rq worker to exit normally "
            "with status 0. Supervisors such as systemd or Docker configured to restart only "
            "on failure would not restart the worker. Exponential backoff allows survival."
        ),
        memory_type=MemoryType.DECISION,
        tags=["rq", "redis", "worker", "timeout", "backoff", "retry"],
        ref_type=SourceRefType.PULL_REQUEST,
        external_id="PR-2526",
    )
    unrelated_retry = _make_memory(
        title="Do not retry jobs whose successful execution was already committed",
        content="Worker must not retry a job after its result was already committed.",
        memory_type=MemoryType.CONSTRAINT,
        tags=["rq", "redis", "worker", "retry", "idempotency"],
        ref_type=SourceRefType.ISSUE,
        external_id="2496",
    )

    # Even if raw vector similarity is slightly lower, hybrid + intent + tag + provenance wins
    pr_score = _score_candidate(pr_2526, vector_sim=0.69, fts_rank=0.45, query_analysis=analysis)
    unrelated_score = _score_candidate(
        unrelated_retry, vector_sim=0.71, fts_rank=0.10, query_analysis=analysis
    )
    assert pr_score > unrelated_score


def test_build_embedding_text_includes_optional_tags_and_refs() -> None:
    text = build_embedding_text(
        title="Retry on timeout",
        memory_type="decision",
        content="Avoid exit 0 on transient Redis socket timeouts.",
        tags=["redis", "timeout"],
        source_references=["pull_request PR-2526"],
    )
    assert "Title: Retry on timeout" in text
    assert "Type: decision" in text
    assert "Tags: redis, timeout" in text
    assert "References: pull_request PR-2526" in text
    assert "Avoid exit 0" in text


class _FakeEmbeddingProvider:
    provider_name = "fake"
    model_name = "fake-embed"
    dimensions = 4

    def __init__(self) -> None:
        self.last_query: str | None = None

    async def embed(self, text: str, *, task_type: EmbeddingTaskType) -> EmbeddingResult:
        self.last_query = text
        return EmbeddingResult(
            vector=[1.0, 0.0, 0.0, 0.0],
            provider=self.provider_name,
            model=self.model_name,
            dimensions=self.dimensions,
        )


class _FakeSearchRepo:
    def __init__(
        self,
        primary: list[tuple[Memory, float]],
        related: list[tuple[Memory, float]],
    ) -> None:
        self._primary = primary
        self._related = related
        self.last_analysis = None

    async def search_semantic(self, **kwargs):  # type: ignore[no-untyped-def]
        self.last_analysis = kwargs.get("query_analysis")
        return self._primary

    async def find_related_memories(self, **kwargs):  # type: ignore[no-untyped-def]
        return self._related


@pytest.mark.asyncio
async def test_search_service_expands_historical_query_and_returns_related_memories() -> None:
    issue_2598 = _make_memory(
        title="Account for Redis timeout backoff when enforcing max_idle_time",
        content="Timeout recovery retries without updating max_idle_time.",
        tags=["rq", "redis", "worker", "timeout", "backoff"],
        external_id="2598",
    )
    pr_2526 = _make_memory(
        title="Retry Redis operations on socket timeout instead of exiting worker",
        content="Motivation: socket timeout caused exit status 0 so systemd did not restart.",
        memory_type=MemoryType.DECISION,
        tags=["rq", "redis", "worker", "timeout", "backoff"],
        ref_type=SourceRefType.PULL_REQUEST,
        external_id="PR-2526",
    )

    provider = _FakeEmbeddingProvider()
    repo = _FakeSearchRepo(primary=[(issue_2598, 0.72)], related=[(pr_2526, 0.65)])
    service = SemanticSearchService(repo, EmbeddingService(provider))

    query = (
        "Why was the Redis timeout retry behavior implemented "
        "instead of terminating the worker?"
    )
    response = await service.search(
        SemanticSearchRequest(
            query=query,
            repository_id="rq",
            top_k=5,
        )
    )

    assert provider.last_query is not None
    assert "original motivation" in provider.last_query
    assert repo.last_analysis is not None
    assert repo.last_analysis.is_historical is True
    assert response.total == 1
    assert response.results[0].memory.id == issue_2598.id
    assert len(response.related_memories) == 1
    assert response.related_memories[0].memory.id == pr_2526.id
    assert response.related_memories[0].match_reasons == ["related_context"]
