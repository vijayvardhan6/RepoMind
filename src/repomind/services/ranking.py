"""Configurable hybrid fusion (RRF), reranking, and diversity selection (MMR)."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from repomind.core.config import Settings
from repomind.models.memory import Memory
from repomind.schemas.enums import MemoryStatus, MemoryType, SourceRefType
from repomind.services.query_analysis import QueryAnalysis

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

_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
_IDENT_BOUNDARY_CACHE: dict[str, re.Pattern[str]] = {}


def _memory_full_text(memory: Memory) -> str:
    tags = " ".join(memory.tags or [])
    return f"{memory.title}\n{memory.content}\n{tags}"


def _build_ident_pattern(identifier: str) -> re.Pattern[str]:
    cached = _IDENT_BOUNDARY_CACHE.get(identifier)
    if cached is not None:
        return cached
    escaped = re.escape(identifier)
    # Match exact identifier without allowing extra word chars to fuse into it
    # (preserves `--burst`, `--with-scheduler`, `__main__`, `first_seen`, `BLPOP`, `WRONGTYPE`).
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_-])", re.IGNORECASE)
    _IDENT_BOUNDARY_CACHE[identifier] = pattern
    return pattern


def count_exact_identifier_matches(text: str, identifiers: tuple[str, ...]) -> int:
    """Count distinct technical identifiers that appear literally in ``text``."""
    if not identifiers:
        return 0
    return sum(1 for ident in identifiers if _build_ident_pattern(ident).search(text))


def compute_exact_identifier_ratio(memory: Memory, identifiers: tuple[str, ...]) -> float:
    """Return fraction [0.0, 1.0] of query technical identifiers matched verbatim."""
    if not identifiers:
        return 0.0
    text = _memory_full_text(memory)
    hits = count_exact_identifier_matches(text, identifiers)
    return hits / len(identifiers)


@dataclass(frozen=True)
class RetrievalConfig:
    """Runtime configuration for retrieval fusion, hubness control, reranking, and MMR."""

    strategy: str = "hybrid_rrf"
    rrf_k: int = 60
    vector_weight: float = 1.0
    fts_weight: float = 0.7
    simple_fts_weight: float = 0.8
    exact_ident_weight: float = 1.2
    tag_weight: float = 0.06
    intent_weight: float = 0.08
    hubness_penalty: float = 0.0
    rerank_enabled: bool = False
    rerank_backend: str = "none"
    rerank_candidate_k: int = 10
    rerank_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    mmr_enabled: bool = False
    mmr_lambda: float = 0.75
    mmr_candidate_k: int = 15

    @classmethod
    def from_settings(cls, settings: Settings) -> RetrievalConfig:
        return cls(
            strategy=settings.retrieval_strategy,
            rrf_k=settings.retrieval_rrf_k,
            vector_weight=settings.retrieval_vector_weight,
            fts_weight=settings.retrieval_fts_weight,
            simple_fts_weight=settings.retrieval_simple_fts_weight,
            exact_ident_weight=settings.retrieval_exact_ident_weight,
            tag_weight=settings.retrieval_tag_weight,
            intent_weight=settings.retrieval_intent_weight,
            hubness_penalty=settings.retrieval_hubness_penalty,
            rerank_enabled=settings.rerank_enabled,
            rerank_backend=settings.rerank_backend,
            rerank_candidate_k=settings.rerank_candidate_k,
            rerank_model=settings.rerank_model,
            mmr_enabled=settings.mmr_enabled,
            mmr_lambda=settings.mmr_lambda,
            mmr_candidate_k=settings.mmr_candidate_k,
        )


@dataclass
class CandidateSignals:
    """Raw retrieval signals collected for a single candidate memory."""

    memory: Memory
    vector_sim: float = 0.0
    fts_rank: float = 0.0
    simple_fts_rank: float = 0.0
    exact_ident_hits: int = 0
    exact_ident_ratio: float = 0.0
    vec_rank: int | None = None
    fts_pos: int | None = None
    simple_fts_pos: int | None = None
    exact_pos: int | None = None


def _compute_tag_and_intent_scores(
    memory: Memory,
    query_analysis: QueryAnalysis,
    *,
    tag_idf: dict[str, float] | None = None,
) -> tuple[float, float, float]:
    """Compute (tag_score, ref_score, intent_score) in [0.0, 1.0]."""
    tag_tokens = {t.lower().replace("-", "_") for t in (memory.tags or [])}
    tag_subtokens = {
        part
        for t in (memory.tags or [])
        for part in t.lower().replace("-", "_").split("_")
        if part
    }
    all_tag_terms = tag_tokens | tag_subtokens
    kw_set = set(query_analysis.keywords)

    tag_score = 0.0
    if kw_set and all_tag_terms:
        matched = kw_set & all_tag_terms
        if matched:
            if tag_idf:
                weighted_hits = sum(tag_idf.get(term, 1.0) for term in matched)
                max_possible = sum(
                    sorted((tag_idf.get(term, 1.0) for term in kw_set), reverse=True)[:4]
                )
                tag_score = min(1.0, weighted_hits / max_possible) if max_possible > 0 else 0.0
            else:
                tag_score = min(1.0, len(matched) / min(len(kw_set), 4))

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
    return tag_score, ref_score, intent_score


def compute_corpus_tag_idf(memories: list[Memory]) -> dict[str, float]:
    """Compute smoothed IDF weights over tags in the candidate pool.

    Broad tags appearing on many memories (e.g. ``rq``, ``redis``, ``worker``) receive
    lower weight than narrow domain tags (e.g. ``intermediate_queue``, ``scheduler``).
    """
    n = len(memories)
    if n <= 1:
        return {}
    df: Counter[str] = Counter()
    for mem in memories:
        terms = {t.lower().replace("-", "_") for t in (mem.tags or [])}
        terms |= {
            part
            for t in (mem.tags or [])
            for part in t.lower().replace("-", "_").split("_")
            if part
        }
        for term in terms:
            df[term] += 1
    return {term: math.log((n + 1.0) / (count + 1.0)) + 1.0 for term, count in df.items()}


def fuse_candidates_rrf(
    candidates: list[CandidateSignals],
    query_analysis: QueryAnalysis | None,
    config: RetrievalConfig,
) -> list[tuple[Memory, float]]:
    """Fuse vector, English FTS, unstemmed simple FTS, and exact identifier matches via RRF.

    Produces bounded [0.0, 1.0] scores ordered descending. When ``query_analysis`` is None,
    returns clamped cosine similarity directly.
    """
    if not candidates:
        return []
    if query_analysis is None:
        results = [
            (c.memory, max(0.0, min(1.0, float(c.vector_sim))))
            for c in candidates
        ]
        results.sort(key=lambda item: item[1], reverse=True)
        return results

    # Populate 1-indexed ranks for each retrieval channel
    vec_sorted = sorted(candidates, key=lambda c: c.vector_sim, reverse=True)
    for rank, c in enumerate(vec_sorted, start=1):
        c.vec_rank = rank

    fts_positive = [c for c in candidates if c.fts_rank > 0.0]
    fts_positive.sort(key=lambda c: c.fts_rank, reverse=True)
    for rank, c in enumerate(fts_positive, start=1):
        c.fts_pos = rank

    simple_positive = [c for c in candidates if c.simple_fts_rank > 0.0]
    simple_positive.sort(key=lambda c: c.simple_fts_rank, reverse=True)
    for rank, c in enumerate(simple_positive, start=1):
        c.simple_fts_pos = rank

    exact_positive = [c for c in candidates if c.exact_ident_hits > 0]
    exact_positive.sort(key=lambda c: (c.exact_ident_ratio, c.vector_sim), reverse=True)
    for rank, c in enumerate(exact_positive, start=1):
        c.exact_pos = rank

    k = float(config.rrf_k)
    tag_idf = compute_corpus_tag_idf([c.memory for c in candidates])

    # Max possible RRF for normalization (only active channels contribute)
    max_rrf = config.vector_weight / (k + 1.0)
    if fts_positive:
        max_rrf += config.fts_weight / (k + 1.0)
    if simple_positive:
        max_rrf += config.simple_fts_weight / (k + 1.0)
    if exact_positive:
        max_rrf += config.exact_ident_weight / (k + 1.0)

    # P1: Generic hubness dampening based on vector similarity distribution within pool
    vec_sims = [max(0.0, min(1.0, float(c.vector_sim))) for c in candidates]
    mean_sim = sum(vec_sims) / len(vec_sims) if vec_sims else 0.0

    # Compute title/content token IDF within the candidate pool for specificity
    doc_freq: Counter[str] = Counter()
    mem_tokens: dict[UUID, set[str]] = {}
    for c in candidates:
        toks = {t.lower() for t in _WORD_RE.findall(_memory_full_text(c.memory)) if len(t) >= 2}
        mem_tokens[c.memory.id] = toks
        for tok in toks:
            doc_freq[tok] += 1
    n_docs = len(candidates)

    scored: list[tuple[Memory, float]] = []
    for c in candidates:
        clamped_vec = max(0.0, min(1.0, float(c.vector_sim)))
        rrf_raw = config.vector_weight / (k + (c.vec_rank or len(candidates) + 1))
        if c.fts_pos is not None:
            rrf_raw += config.fts_weight / (k + c.fts_pos)
        if c.simple_fts_pos is not None:
            rrf_raw += config.simple_fts_weight / (k + c.simple_fts_pos)
        if c.exact_pos is not None:
            rrf_raw += config.exact_ident_weight / (k + c.exact_pos)

        rrf_norm = (rrf_raw / max_rrf) if max_rrf > 0.0 else 0.0

        tag_score, ref_score, intent_score = _compute_tag_and_intent_scores(
            c.memory,
            query_analysis,
            tag_idf=tag_idf,
        )

        # Specificity bonus: reward matching rare query tokens over generic corpus words
        specificity_bonus = 0.0
        if config.hubness_penalty > 0.0 and n_docs > 2 and query_analysis.keywords:
            toks = mem_tokens.get(c.memory.id, set())
            matched_kw = [kw for kw in query_analysis.keywords if kw in toks]
            if matched_kw:
                avg_idf = sum(
                    math.log((n_docs + 1.0) / (doc_freq.get(kw, 0) + 1.0)) for kw in matched_kw
                ) / len(matched_kw)
                max_idf = math.log((n_docs + 1.0) / 1.0)
                specificity_bonus = (avg_idf / max_idf) if max_idf > 0 else 0.0

            # Penalize very long/broad documents slightly when hubness_penalty > 0
            doc_len = max(1, len(c.memory.content or ""))
            length_penalty = min(1.0, max(0.0, (doc_len - 450) / 500.0))
            generic_penalty = config.hubness_penalty * (
                0.5 * length_penalty + 0.5 * (1.0 - specificity_bonus)
            )
            # Only penalize candidates that are close to pool mean rather than clear winners
            specificity_bonus = -generic_penalty if clamped_vec < mean_sim + 0.12 else 0.0

        exact_bonus = 0.08 * c.exact_ident_ratio if c.exact_ident_hits > 0 else 0.0
        status_adj = -0.04 if c.memory.status == MemoryStatus.SUPERSEDED.value else 0.0
        conf_score = max(0.0, min(1.0, float(c.memory.confidence)))

        # Blend RRF rank fusion with calibrated vector similarity so scores remain
        # well-spread in [0.0, 1.0] while honoring multi-channel rank agreement.
        combined = (
            0.52 * clamped_vec
            + 0.34 * rrf_norm
            + config.tag_weight * tag_score
            + config.intent_weight * max(ref_score, intent_score)
            + exact_bonus
            + 0.02 * conf_score
            + specificity_bonus
            + status_adj
        )
        scored.append((c.memory, max(0.0, min(1.0, combined))))

    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


class RerankerProtocol(Protocol):
    """Optional second-stage reranker operating on Top-N candidate memories."""

    def rerank(
        self,
        query: str,
        candidates: list[tuple[Memory, float]],
        *,
        top_k: int,
        query_analysis: QueryAnalysis | None = None,
    ) -> list[tuple[Memory, float]]: ...


class LexicalCausalReranker:
    """Zero-dependency second-stage reranker combining IDF overlap, title match, and exact symbols.

    Designed to separate specific engineering matches from broadly worded hub memories
    when optional ML cross-encoder dependencies (e.g. sentence-transformers) are absent.
    """

    def rerank(
        self,
        query: str,
        candidates: list[tuple[Memory, float]],
        *,
        top_k: int,
        query_analysis: QueryAnalysis | None = None,
    ) -> list[tuple[Memory, float]]:
        if not candidates or top_k <= 0:
            return []
        if query_analysis is None:
            return candidates[:top_k]

        q_keywords = set(query_analysis.keywords)
        if not q_keywords and not query_analysis.identifiers:
            return candidates[:top_k]

        n_docs = len(candidates)
        title_tokens: dict[UUID, set[str]] = {}
        body_tokens: dict[UUID, set[str]] = {}
        df: Counter[str] = Counter()

        for mem, _ in candidates:
            t_toks = {t.lower() for t in _WORD_RE.findall(mem.title or "") if len(t) >= 2}
            b_toks = {t.lower() for t in _WORD_RE.findall(mem.content or "") if len(t) >= 2}
            title_tokens[mem.id] = t_toks
            body_tokens[mem.id] = b_toks
            for tok in t_toks | b_toks:
                df[tok] += 1

        # Compute BM25-like IDF weights across the candidate pool
        idf: dict[str, float] = {}
        for kw in q_keywords:
            count = df.get(kw, 0)
            idf[kw] = math.log((n_docs - count + 0.5) / (count + 0.5) + 1.0)
        max_total_idf = sum(idf.values()) or 1.0

        rescored: list[tuple[Memory, float]] = []
        for mem, base_score in candidates:
            t_toks = title_tokens[mem.id]
            b_toks = body_tokens[mem.id]
            all_toks = t_toks | b_toks

            matched_idf = sum(idf[kw] for kw in q_keywords if kw in all_toks)
            idf_coverage = matched_idf / max_total_idf

            title_hits = sum(idf[kw] for kw in q_keywords if kw in t_toks)
            title_coverage = title_hits / max_total_idf

            ident_ratio = compute_exact_identifier_ratio(mem, query_analysis.identifiers)

            rerank_score = (
                0.85 * base_score
                + 0.08 * idf_coverage
                + 0.05 * title_coverage
                + 0.10 * ident_ratio
            )
            rescored.append((mem, max(0.0, min(1.0, rerank_score))))

        rescored.sort(key=lambda item: item[1], reverse=True)
        return rescored[:top_k]


class CrossEncoderReranker:
    """Optional cross-encoder reranker backed by ``sentence-transformers``.

    Lazily imports ``sentence_transformers.CrossEncoder`` so the core RepoMind package
    remains lightweight when cross-encoder reranking is disabled.
    """

    def __init__(self, model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2") -> None:
        self._model_name = model_name
        self._model = None

    def _get_model(self):  # type: ignore[no-untyped-def]
        if self._model is None:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:
                raise RuntimeError(
                    "Cross-encoder reranking requires optional package 'sentence-transformers'."
                ) from exc
            self._model = CrossEncoder(self._model_name)
        return self._model

    def rerank(
        self,
        query: str,
        candidates: list[tuple[Memory, float]],
        *,
        top_k: int,
        query_analysis: QueryAnalysis | None = None,
    ) -> list[tuple[Memory, float]]:
        if not candidates or top_k <= 0:
            return []
        model = self._get_model()
        pairs = [(query, f"{mem.title}\n{mem.content}") for mem, _ in candidates]
        logits = model.predict(pairs)

        def _sigmoid(x: float) -> float:
            try:
                return 1.0 / (1.0 + math.exp(-float(x)))
            except OverflowError:
                return 0.0 if x < 0 else 1.0

        rescored = [
            (mem, max(0.0, min(1.0, 0.5 * base_score + 0.5 * _sigmoid(logit))))
            for (mem, base_score), logit in zip(candidates, logits, strict=False)
        ]
        rescored.sort(key=lambda item: item[1], reverse=True)
        return rescored[:top_k]


def create_reranker(config: RetrievalConfig) -> RerankerProtocol | None:
    """Instantiate the configured optional reranker, or return None if disabled."""
    if not config.rerank_enabled or config.rerank_backend == "none":
        return None
    if config.rerank_backend == "lexical":
        return LexicalCausalReranker()
    if config.rerank_backend == "cross_encoder":
        return CrossEncoderReranker(model_name=config.rerank_model)
    return None


def _memory_similarity_jaccard(a: Memory, b: Memory) -> float:
    """Compute lightweight lexical + tag Jaccard similarity between two memories."""
    toks_a = {
        t.lower()
        for t in _WORD_RE.findall(f"{a.title} {' '.join(a.tags or [])}")
        if len(t) >= 3
    }
    toks_b = {
        t.lower()
        for t in _WORD_RE.findall(f"{b.title} {' '.join(b.tags or [])}")
        if len(t) >= 3
    }
    if not toks_a or not toks_b:
        return 0.0
    return len(toks_a & toks_b) / len(toks_a | toks_b)


def mmr_select(
    candidates: list[tuple[Memory, float]],
    *,
    top_k: int,
    lambda_param: float = 0.75,
) -> list[tuple[Memory, float]]:
    """Select diverse yet relevant memories using Maximal Marginal Relevance (MMR).

    Always preserves the #1 highest-scoring result to protect primary-result relevance (MRR).
    """
    if not candidates or top_k <= 0:
        return []
    if len(candidates) <= 1 or top_k == 1:
        return candidates[:top_k]

    lam = max(0.0, min(1.0, lambda_param))
    selected: list[tuple[Memory, float]] = [candidates[0]]
    remaining = list(candidates[1:])

    while remaining and len(selected) < top_k:
        best_idx = 0
        best_mmr = float("-inf")
        for idx, (mem, rel) in enumerate(remaining):
            max_sim = max(_memory_similarity_jaccard(mem, sel_mem) for sel_mem, _ in selected)
            mmr_score = lam * rel - (1.0 - lam) * max_sim
            if mmr_score > best_mmr:
                best_mmr = mmr_score
                best_idx = idx
        selected.append(remaining.pop(best_idx))

    return selected
