"""SQLAlchemy repository for canonical memory persistence and querying."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from repomind.models.memory import (
    Memory,
    MemoryEmbedding,
    MemoryFeedback,
    MemorySourceReference,
)
from repomind.schemas.enums import (
    EmbeddingStatus,
    MemoryStatus,
    MemoryType,
    SourceRefType,
)
from repomind.schemas.memory import MemoryListFilters
from repomind.schemas.search import SemanticSearchRequest
from repomind.services.query_analysis import QueryAnalysis
from repomind.services.ranking import (
    CandidateSignals,
    RetrievalConfig,
    count_exact_identifier_matches,
    fuse_candidates_rrf,
)

_RATIONALE_MARKERS = (
    "motivation",
    "rationale",
    "instead of",
    "originally",
    "because",
    "prevent",
    "avoid",
    "exit",
    "status 0",
    "introduced",
    "systemd",
    "docker",
    "survive",
)

_ISSUE_MARKERS = (
    "limitation",
    "limitations",
    "outage",
    "without enforcing",
    "bug",
    "fail",
    "exceed",
    "issue",
)


def _score_candidate(
    memory: Memory,
    vector_sim: float,
    fts_rank: float,
    query_analysis: QueryAnalysis | None,
) -> float:
    """Compute a bounded [0.0, 1.0] hybrid relevance score for a candidate memory."""
    clamped_vec = max(0.0, min(1.0, float(vector_sim)))
    if query_analysis is None:
        return clamped_vec

    fts_score = (fts_rank / (1.0 + fts_rank)) if fts_rank > 0.0 else 0.0

    # Tag overlap score
    tag_tokens = {t.lower().replace("-", "_") for t in memory.tags}
    tag_subtokens = {
        part
        for t in memory.tags
        for part in t.lower().replace("-", "_").split("_")
        if part
    }
    all_tag_terms = tag_tokens | tag_subtokens
    kw_set = set(query_analysis.keywords)
    if kw_set and all_tag_terms:
        matches = len(kw_set & all_tag_terms)
        tag_score = min(1.0, matches / min(len(kw_set), 4))
    else:
        tag_score = 0.0

    # Provenance & external reference score
    ref_score = 0.0
    refs = memory.source_references or []
    if query_analysis.external_refs:
        for ref in refs:
            ext = (ref.external_id or "").lower()
            url = (ref.url or "").lower()
            if any(r in ext or r in url for r in query_analysis.external_refs):
                ref_score = 1.0
                break
    if ref_score == 0.0:
        ref_types = {ref.ref_type for ref in refs}
        origin_refs = {
            SourceRefType.PULL_REQUEST.value,
            SourceRefType.COMMIT.value,
            SourceRefType.DOCUMENT.value,
        }
        issue_refs = {SourceRefType.ISSUE.value, SourceRefType.INCIDENT.value}
        if (query_analysis.prefers_origin and ref_types & origin_refs) or (
            query_analysis.prefers_issues and ref_types & issue_refs
        ):
            ref_score = 0.5

    # Memory type & rationale/issue intent alignment
    intent_score = 0.0
    text_lower = f"{memory.title} {memory.content}".lower()
    if query_analysis.prefers_origin:
        if memory.memory_type == MemoryType.DECISION.value:
            intent_score += 0.6
        elif memory.memory_type == MemoryType.PATTERN.value:
            intent_score += 0.35
        elif memory.memory_type == MemoryType.CONSTRAINT.value:
            intent_score += 0.15
        marker_hits = sum(1 for m in _RATIONALE_MARKERS if m in text_lower)
        intent_score += min(0.4, marker_hits * 0.15)
    if query_analysis.prefers_issues:
        if memory.memory_type in {MemoryType.INCIDENT.value, MemoryType.PITFALL.value}:
            intent_score += 0.6
        elif memory.memory_type == MemoryType.CONSTRAINT.value:
            intent_score += 0.35
        marker_hits = sum(1 for m in _ISSUE_MARKERS if m in text_lower)
        intent_score += min(0.4, marker_hits * 0.15)
    intent_score = min(1.0, intent_score)

    status_adj = -0.04 if memory.status == MemoryStatus.SUPERSEDED.value else 0.0
    conf_score = max(0.0, min(1.0, float(memory.confidence)))

    combined = (
        0.70 * clamped_vec
        + 0.14 * fts_score
        + 0.08 * tag_score
        + 0.08 * max(ref_score, intent_score)
        + 0.02 * conf_score
        + status_adj
    )
    return max(0.0, min(1.0, combined))


class MemoryRepository:
    """Repository encapsulating all SQLAlchemy operations for Memory records."""

    def __init__(
        self,
        session: AsyncSession,
        retrieval_config: RetrievalConfig | None = None,
    ) -> None:
        self._session = session
        self._retrieval_config = retrieval_config or RetrievalConfig()

    async def create(self, memory: Memory) -> Memory:
        """Persist a new Memory record with its attached source references."""
        self._session.add(memory)
        await self._session.flush()
        loaded = await self.get_by_id(memory.repository_id, memory.id)
        return loaded if loaded is not None else memory

    async def get_by_id(self, repository_id: str, memory_id: UUID) -> Memory | None:
        """Fetch a single Memory scoped by repository_id, eager-loading provenance."""
        stmt = (
            select(Memory)
            .where(Memory.repository_id == repository_id, Memory.id == memory_id)
            .options(selectinload(Memory.source_references))
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_memories(
        self,
        repository_id: str,
        filters: MemoryListFilters,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Memory], int]:
        """List memories in a repository with metadata filters and pagination."""
        conditions = [Memory.repository_id == repository_id]

        if filters.statuses:
            conditions.append(Memory.status.in_([s.value for s in filters.statuses]))
        if filters.memory_types:
            conditions.append(Memory.memory_type.in_([t.value for t in filters.memory_types]))
        if filters.scope is not None:
            conditions.append(Memory.scope == filters.scope.value)
        if filters.service_name is not None:
            conditions.append(Memory.service_name == filters.service_name)
        if filters.module_name is not None:
            conditions.append(Memory.module_name == filters.module_name)
        if filters.created_by is not None:
            conditions.append(Memory.created_by == filters.created_by)
        if filters.min_confidence is not None:
            conditions.append(Memory.confidence >= filters.min_confidence)
        if filters.tags:
            conditions.append(Memory.tags.overlap(filters.tags))
        if filters.scope_paths:
            conditions.append(Memory.scope_paths.overlap(filters.scope_paths))

        count_stmt = select(func.count(Memory.id)).where(*conditions)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(Memory)
            .where(*conditions)
            .options(selectinload(Memory.source_references))
            .order_by(Memory.created_at.desc(), Memory.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(items_stmt)).scalars().all())
        return items, total

    async def save(self, memory: Memory) -> Memory:
        """Flush changes on an existing Memory and return the refreshed instance."""
        await self._session.flush()
        loaded = await self.get_by_id(memory.repository_id, memory.id)
        return loaded if loaded is not None else memory

    async def replace_source_references(
        self,
        memory: Memory,
        new_references: list[MemorySourceReference],
    ) -> None:
        """Replace provenance references on a Memory within the current transaction."""
        memory.source_references.clear()
        await self._session.flush()
        memory.source_references.extend(new_references)
        await self._session.flush()

    async def upsert_embedding(self, embedding_record: MemoryEmbedding) -> MemoryEmbedding:
        """Insert or update a MemoryEmbedding for (memory_id, embedding_model)."""
        stmt = select(MemoryEmbedding).where(
            MemoryEmbedding.memory_id == embedding_record.memory_id,
            MemoryEmbedding.embedding_model == embedding_record.embedding_model,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            self._session.add(embedding_record)
            await self._session.flush()
            return embedding_record

        existing.provider = embedding_record.provider
        existing.dimensions = embedding_record.dimensions
        existing.content_hash = embedding_record.content_hash
        existing.status = embedding_record.status
        existing.error_message = embedding_record.error_message
        existing.embedding = embedding_record.embedding
        existing.updated_at = embedding_record.updated_at
        await self._session.flush()
        return existing

    async def search_semantic(
        self,
        *,
        repository_id: str,
        query_vector: list[float],
        embedding_provider: str,
        embedding_model: str,
        filters: SemanticSearchRequest,
        query_analysis: QueryAnalysis | None = None,
        retrieval_config: RetrievalConfig | None = None,
        limit_override: int | None = None,
    ) -> list[tuple[Memory, float]]:
        """Perform hybrid pgvector + PostgreSQL FTS (English & unstemmed simple) search."""
        cfg = retrieval_config or self._retrieval_config
        effective_limit = limit_override if limit_override is not None else filters.top_k

        distance = MemoryEmbedding.embedding.cosine_distance(query_vector)
        similarity = (1.0 - distance).label("similarity")

        searchable_text_expr = func.concat_ws(
            " ",
            Memory.title,
            Memory.content,
            func.array_to_string(Memory.tags, " "),
        )

        or_tsquery_str = query_analysis.build_or_tsquery() if query_analysis is not None else ""
        if or_tsquery_str:
            tsvector_expr = func.to_tsvector("english", searchable_text_expr)
            tsquery_expr = func.to_tsquery("english", or_tsquery_str)
            fts_rank_expr = func.ts_rank_cd(tsvector_expr, tsquery_expr).label("fts_rank")
        else:
            tsvector_expr = None
            tsquery_expr = None
            fts_rank_expr = literal(0.0).label("fts_rank")

        simple_tsquery_str = (
            query_analysis.build_simple_tsquery() if query_analysis is not None else ""
        )
        if simple_tsquery_str:
            simple_tsvector_expr = func.to_tsvector("simple", searchable_text_expr)
            simple_tsquery_expr = func.to_tsquery("simple", simple_tsquery_str)
            simple_fts_rank_expr = func.ts_rank_cd(
                simple_tsvector_expr, simple_tsquery_expr
            ).label("simple_fts_rank")
        else:
            simple_tsvector_expr = None
            simple_tsquery_expr = None
            simple_fts_rank_expr = literal(0.0).label("simple_fts_rank")

        base_conditions = [
            Memory.repository_id == repository_id,
            MemoryEmbedding.status == EmbeddingStatus.READY.value,
            MemoryEmbedding.embedding.is_not(None),
            MemoryEmbedding.provider == embedding_provider,
            MemoryEmbedding.embedding_model == embedding_model,
        ]

        if filters.status:
            base_conditions.append(Memory.status.in_([s.value for s in filters.status]))
        elif query_analysis is not None and query_analysis.is_historical:
            base_conditions.append(
                Memory.status.notin_(
                    [
                        MemoryStatus.REJECTED.value,
                        MemoryStatus.DEPRECATED.value,
                    ]
                )
            )
        else:
            base_conditions.append(
                Memory.status.notin_(
                    [
                        MemoryStatus.REJECTED.value,
                        MemoryStatus.DEPRECATED.value,
                        MemoryStatus.SUPERSEDED.value,
                    ]
                )
            )

        if filters.memory_type:
            base_conditions.append(Memory.memory_type.in_([t.value for t in filters.memory_type]))
        if filters.scope is not None:
            base_conditions.append(Memory.scope == filters.scope.value)
        if filters.service_name is not None:
            base_conditions.append(Memory.service_name == filters.service_name)
        if filters.module_name is not None:
            base_conditions.append(Memory.module_name == filters.module_name)
        if filters.tags:
            base_conditions.append(Memory.tags.overlap(filters.tags))

        candidate_limit = min(max(effective_limit * 5, 50), 200)
        vector_conditions = [*base_conditions, distance <= (1.0 - filters.min_similarity)]

        vector_stmt = (
            select(Memory, similarity, fts_rank_expr, simple_fts_rank_expr)
            .join(MemoryEmbedding, MemoryEmbedding.memory_id == Memory.id)
            .where(*vector_conditions)
            .options(selectinload(Memory.source_references))
            .order_by(distance.asc())
            .limit(candidate_limit)
        )
        vector_rows = (await self._session.execute(vector_stmt)).all()

        candidates: dict[UUID, CandidateSignals] = {}
        for memory, vec_sim, fts_rank, simple_fts_rank in vector_rows:
            candidates[memory.id] = CandidateSignals(
                memory=memory,
                vector_sim=max(0.0, min(1.0, float(vec_sim))),
                fts_rank=max(0.0, float(fts_rank or 0.0)),
                simple_fts_rank=max(0.0, float(simple_fts_rank or 0.0)),
            )

        # Supplement with lexical / unstemmed / exact-identifier / external_ref matches
        # when no strict min_similarity threshold is requested.
        if (
            (tsvector_expr is not None or simple_tsvector_expr is not None)
            and filters.min_similarity == 0.0
        ):
            lexical_filters = []
            if tsvector_expr is not None and tsquery_expr is not None:
                lexical_filters.append(tsvector_expr.op("@@")(tsquery_expr))
            if simple_tsvector_expr is not None and simple_tsquery_expr is not None:
                lexical_filters.append(simple_tsvector_expr.op("@@")(simple_tsquery_expr))
            if query_analysis is not None and query_analysis.identifiers:
                for ident in query_analysis.identifiers:
                    lexical_filters.append(searchable_text_expr.ilike(f"%{ident}%"))
            if query_analysis is not None and query_analysis.external_refs:
                ref_subq = select(MemorySourceReference.memory_id).where(
                    or_(
                        *[
                            MemorySourceReference.external_id.ilike(f"%{ref}%")
                            for ref in query_analysis.external_refs
                        ]
                    )
                )
                lexical_filters.append(Memory.id.in_(ref_subq))

            if lexical_filters:
                lexical_stmt = (
                    select(Memory, similarity, fts_rank_expr, simple_fts_rank_expr)
                    .join(MemoryEmbedding, MemoryEmbedding.memory_id == Memory.id)
                    .where(*base_conditions, or_(*lexical_filters))
                    .options(selectinload(Memory.source_references))
                    .order_by(simple_fts_rank_expr.desc(), fts_rank_expr.desc(), distance.asc())
                    .limit(min(max(effective_limit * 2, 20), 50))
                )
                lexical_rows = (await self._session.execute(lexical_stmt)).all()
                for memory, vec_sim, fts_rank, simple_fts_rank in lexical_rows:
                    if memory.id not in candidates:
                        candidates[memory.id] = CandidateSignals(
                            memory=memory,
                            vector_sim=max(0.0, min(1.0, float(vec_sim))),
                            fts_rank=max(0.0, float(fts_rank or 0.0)),
                            simple_fts_rank=max(0.0, float(simple_fts_rank or 0.0)),
                        )

        # Populate exact identifier match signals without English stemming
        identifiers = query_analysis.identifiers if query_analysis is not None else ()
        if identifiers:
            n_idents = len(identifiers)
            for sig in candidates.values():
                text_blob = (
                    f"{sig.memory.title}\n{sig.memory.content}\n"
                    f"{' '.join(sig.memory.tags or [])}"
                )
                hits = count_exact_identifier_matches(text_blob, identifiers)
                sig.exact_ident_hits = hits
                sig.exact_ident_ratio = hits / n_idents

        if cfg.strategy == "hybrid_rrf":
            scored = fuse_candidates_rrf(list(candidates.values()), query_analysis, cfg)
        else:
            scored = [
                (
                    sig.memory,
                    _score_candidate(
                        sig.memory,
                        sig.vector_sim,
                        sig.fts_rank,
                        query_analysis,
                    ),
                )
                for sig in candidates.values()
            ]
            scored.sort(key=lambda item: item[1], reverse=True)

        return scored[:effective_limit]

    async def find_related_memories(
        self,
        *,
        repository_id: str,
        seed_memories: list[Memory],
        exclude_ids: set[UUID],
        limit: int = 5,
        include_superseded: bool = False,
    ) -> list[tuple[Memory, float]]:
        """Discover related memories in the same repository via tags, modules, paths, and links."""
        if not seed_memories or limit <= 0:
            return []

        seed_ids = {m.id for m in seed_memories}
        seed_tags = sorted(
            {t for m in seed_memories for t in (m.tags or []) if t.lower() != repository_id.lower()}
        )
        seed_modules = sorted({m.module_name for m in seed_memories if m.module_name})
        seed_paths = sorted({p for m in seed_memories for p in (m.scope_paths or [])})
        linked_parent_ids = {
            m.supersedes_memory_id for m in seed_memories if m.supersedes_memory_id is not None
        }

        relation_clauses = []
        if seed_tags:
            relation_clauses.append(Memory.tags.overlap(seed_tags))
        if seed_modules:
            relation_clauses.append(Memory.module_name.in_(seed_modules))
        if seed_paths:
            relation_clauses.append(Memory.scope_paths.overlap(seed_paths))
        if linked_parent_ids:
            relation_clauses.append(Memory.id.in_(linked_parent_ids))
        if seed_ids:
            relation_clauses.append(Memory.supersedes_memory_id.in_(seed_ids))

        if not relation_clauses:
            return []

        excluded_statuses = [MemoryStatus.REJECTED.value, MemoryStatus.DEPRECATED.value]
        if not include_superseded:
            excluded_statuses.append(MemoryStatus.SUPERSEDED.value)

        conditions = [
            Memory.repository_id == repository_id,
            Memory.status.notin_(excluded_statuses),
            or_(*relation_clauses),
        ]
        if exclude_ids:
            conditions.append(Memory.id.notin_(exclude_ids))

        stmt = (
            select(Memory)
            .where(*conditions)
            .options(selectinload(Memory.source_references))
            .limit(min(limit * 4, 40))
        )
        rows = list((await self._session.execute(stmt)).scalars().all())

        seed_tag_set = set(seed_tags)
        seed_module_set = set(seed_modules)
        seed_path_set = set(seed_paths)
        seed_types = {m.memory_type for m in seed_memories}

        related_scored: list[tuple[Memory, float]] = []
        for candidate in rows:
            score = 0.0
            if candidate.id in linked_parent_ids or candidate.supersedes_memory_id in seed_ids:
                score += 0.55
            shared_tags = len(seed_tag_set.intersection(candidate.tags or []))
            if seed_tag_set and shared_tags:
                score += 0.35 * min(1.0, shared_tags / min(len(seed_tag_set), 4))
            if candidate.module_name and candidate.module_name in seed_module_set:
                score += 0.2
            if seed_path_set.intersection(candidate.scope_paths or []):
                score += 0.2
            if (
                candidate.memory_type == MemoryType.DECISION.value
                and MemoryType.DECISION.value not in seed_types
            ):
                score += 0.1
            related_scored.append((candidate, max(0.0, min(1.0, score))))

        related_scored.sort(key=lambda item: item[1], reverse=True)
        return related_scored[:limit]

    async def create_feedback(self, feedback: MemoryFeedback) -> MemoryFeedback:
        """Persist a MemoryFeedback record without modifying the target memory."""
        self._session.add(feedback)
        await self._session.flush()
        return feedback
