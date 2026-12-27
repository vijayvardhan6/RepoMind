"""Unit tests for RRF hybrid fusion, exact identifier matching, reranking, MMR, and cache."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from evaluation.runners.embedding_cache import CachedEmbeddingProvider

from repomind.embeddings.base import EmbeddingResult
from repomind.models.memory import Memory
from repomind.schemas.enums import EmbeddingTaskType, MemoryScope, MemoryStatus, MemoryType
from repomind.services.query_analysis import analyze_query, extract_technical_identifiers
from repomind.services.ranking import (
    CandidateSignals,
    CrossEncoderReranker,
    LexicalCausalReranker,
    RetrievalConfig,
    count_exact_identifier_matches,
    fuse_candidates_rrf,
    mmr_select,
)


def _mem(
    title: str,
    content: str,
    *,
    tags: list[str] | None = None,
    module_name: str | None = None,
    status: MemoryStatus = MemoryStatus.ACTIVE,
) -> Memory:
    now = datetime.now(UTC)
    return Memory(
        id=uuid.uuid4(),
        repository_id="rq",
        title=title,
        content=content,
        memory_type=MemoryType.CONSTRAINT.value,
        scope=MemoryScope.REPOSITORY.value,
        status=status.value,
        confidence=0.98,
        tags=tags or [],
        scope_paths=[],
        extra_metadata={},
        module_name=module_name,
        created_by="test",
        created_at=now,
        updated_at=now,
        source_references=[],
    )


def test_extract_technical_identifiers_preserves_exact_tokens() -> None:
    query = (
        "Check __main__, first_seen, result_ttl, BLPOP, WRONGTYPE, "
        "--burst and --with-scheduler flags with CronScheduler."
    )
    idents = extract_technical_identifiers(query)
    for expected in (
        "__main__",
        "first_seen",
        "result_ttl",
        "BLPOP",
        "WRONGTYPE",
        "--burst",
        "--with-scheduler",
        "CronScheduler",
    ):
        assert expected in idents

    analysis = analyze_query(query)
    simple_tsq = analysis.build_simple_tsquery()
    assert "__main__" in simple_tsq
    assert "first_seen" in simple_tsq
    assert "result_ttl" in simple_tsq
    assert "blpop" in simple_tsq
    assert "wrongtype" in simple_tsq


def test_count_exact_identifier_matches_preserves_cli_flags_and_dunders() -> None:
    text = "Run `rq worker --burst --with-scheduler`; avoid defining jobs in __main__."
    assert count_exact_identifier_matches(text, ("--burst", "--with-scheduler", "__main__")) == 3
    assert count_exact_identifier_matches(text, ("--burst-mode", "BLPOP")) == 0


def test_fuse_candidates_rrf_lifts_exact_identifier_match() -> None:
    analysis = analyze_query("Why does defining a callable inside __main__ break execution?")
    generic_worker = _mem(
        title="RQ isolates job execution using a separate work-horse process",
        content="The worker forks a child process to execute jobs with isolation.",
        tags=["worker", "execution", "process-isolation"],
    )
    exact_main = _mem(
        title="Enqueued jobs require compatible importable functions in worker environments",
        content="Callables defined inside __main__ cannot be imported by remote workers.",
        tags=["job", "serialization", "deployment"],
    )

    candidates = [
        CandidateSignals(
            memory=generic_worker,
            vector_sim=0.69,
            fts_rank=0.20,
            simple_fts_rank=0.10,
            exact_ident_hits=0,
            exact_ident_ratio=0.0,
        ),
        CandidateSignals(
            memory=exact_main,
            vector_sim=0.67,
            fts_rank=0.18,
            simple_fts_rank=0.25,
            exact_ident_hits=1,
            exact_ident_ratio=1.0,
        ),
    ]
    ranked = fuse_candidates_rrf(candidates, analysis, RetrievalConfig(strategy="hybrid_rrf"))
    assert ranked[0][0].id == exact_main.id
    assert ranked[0][1] > ranked[1][1]


def test_lexical_causal_reranker_respects_top_k_and_exact_symbol() -> None:
    analysis = analyze_query("Why does __main__ break worker imports?")
    m1 = _mem("Work-horse isolation", "Forks child process to isolate execution.", tags=["worker"])
    m2 = _mem("Importable callables", "Functions inside __main__ fail import.", tags=["job"])
    m3 = _mem("Burst mode", "Workers exit when queue is empty.", tags=["burst-mode"])

    reranker = LexicalCausalReranker()
    out = reranker.rerank(
        analysis.original_query,
        [(m1, 0.72), (m2, 0.70), (m3, 0.65)],
        top_k=2,
        query_analysis=analysis,
    )
    assert len(out) == 2
    assert out[0][0].id == m2.id


def test_cross_encoder_reranker_raises_clear_error_without_optional_dep() -> None:
    reranker = CrossEncoderReranker()
    m1 = _mem("Title", "Body")
    with pytest.raises(RuntimeError, match="sentence-transformers"):
        reranker.rerank("query", [(m1, 0.5)], top_k=1)


def test_mmr_select_preserves_top1_and_promotes_diversity() -> None:
    a1 = _mem("Worker execution isolation", "Details A", tags=["worker", "execution"])
    a2 = _mem("Worker execution isolation model", "Details A2", tags=["worker", "execution"])
    b1 = _mem("Scheduler lock heartbeat", "Details B", tags=["scheduler", "lock"])

    selected = mmr_select([(a1, 0.90), (a2, 0.85), (b1, 0.84)], top_k=2, lambda_param=0.70)
    assert selected[0][0].id == a1.id
    assert selected[1][0].id == b1.id


class _CountingProvider:
    provider_name = "fake"
    model_name = "fake-v1"
    dimensions = 3

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, text: str, *, task_type: EmbeddingTaskType) -> EmbeddingResult:
        self.calls += 1
        return EmbeddingResult(
            vector=[0.1, 0.2, 0.3],
            provider=self.provider_name,
            model=self.model_name,
            dimensions=self.dimensions,
        )


@pytest.mark.asyncio
async def test_cached_embedding_provider_persists_and_reuses_vectors(tmp_path: Path) -> None:
    cache_file = tmp_path / "embed_cache.json"
    live = _CountingProvider()
    cached = CachedEmbeddingProvider(live, cache_file)

    r1 = await cached.embed("test query", task_type=EmbeddingTaskType.RETRIEVAL_QUERY)
    cached.save()
    assert live.calls == 1
    assert cached.misses == 1
    assert cached.hits == 0

    # Reload in a new instance with no live provider — must hit cache!
    reloaded = CachedEmbeddingProvider(
        None,
        cache_file,
        provider_name="fake",
        model_name="fake-v1",
        dimensions=3,
    )
    r2 = await reloaded.embed("test query", task_type=EmbeddingTaskType.RETRIEVAL_QUERY)
    assert r2.vector == r1.vector
    assert reloaded.hits == 1
    assert reloaded.misses == 0
