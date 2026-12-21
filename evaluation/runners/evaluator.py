"""Evaluation runner that calls the existing RepoMind search API and scores results."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import BaseModel, Field

from evaluation.datasets.schema import EvaluationDataset, EvaluationQuery, QueryFilters
from evaluation.metrics.retrieval import compute_latency_stats, evaluate_query_metrics
from evaluation.runners.config import EvalConfig


class QueryEvaluationResult(BaseModel):
    """Detailed outcome and metrics for a single evaluation query."""

    id: str
    query: str
    category: str
    answerability: str | None = None
    is_negative: bool
    top_k: int
    filters: dict[str, Any] | None = None
    expected_memory_ids: list[str] = Field(default_factory=list)
    retrieved_memory_ids: list[str] = Field(default_factory=list)
    similarity_scores: list[float] = Field(default_factory=list)
    latency_ms: float | None = None
    status_code: int | None = None
    error: str | None = None
    hit_rate_at_k: float | None = None
    recall_at_k: float | None = None
    precision_at_k: float | None = None
    mrr: float | None = None
    ndcg_at_k: float | None = None
    negative_accuracy: float | None = None
    false_positive: float | None = None
    filter_violations: list[dict[str, Any]] = Field(default_factory=list)
    passed: bool = False
    failure_reasons: list[str] = Field(default_factory=list)


class EvaluationReport(BaseModel):
    """Complete reproducible report for a single dataset evaluation run."""

    timestamp: str
    dataset_name: str
    dataset_file: str | None = None
    repository_id: str
    top_k: int
    config: dict[str, Any]
    summary: dict[str, Any]
    category_metrics: dict[str, dict[str, Any]]
    latency: dict[str, float | int]
    failed_cases: list[QueryEvaluationResult]
    results: list[QueryEvaluationResult]


def _check_filter_violations(
    item: dict[str, Any],
    filters: QueryFilters | None,
) -> list[str]:
    """Return human-readable violations if a returned memory contradicts requested filters."""
    if filters is None:
        return []
    memory = item.get("memory") or {}
    violations: list[str] = []

    if filters.service_name is not None and memory.get("service_name") != filters.service_name:
        violations.append(
            f"service_name={memory.get('service_name')!r} != {filters.service_name!r}"
        )
    if filters.module_name is not None and memory.get("module_name") != filters.module_name:
        violations.append(
            f"module_name={memory.get('module_name')!r} != {filters.module_name!r}"
        )
    if filters.scope is not None and memory.get("scope") != filters.scope.value:
        violations.append(f"scope={memory.get('scope')!r} != {filters.scope.value!r}")
    if filters.memory_type is not None:
        allowed_types = {mt.value for mt in filters.memory_type}
        if memory.get("memory_type") not in allowed_types:
            violations.append(
                f"memory_type={memory.get('memory_type')!r} not in {sorted(allowed_types)}"
            )
    if filters.status is not None:
        allowed_statuses = {st.value for st in filters.status}
        if memory.get("status") not in allowed_statuses:
            violations.append(
                f"status={memory.get('status')!r} not in {sorted(allowed_statuses)}"
            )
    if filters.tags:
        memory_tags = set(memory.get("tags") or [])
        missing_tags = set(filters.tags) - memory_tags
        if missing_tags:
            violations.append(f"missing tags {sorted(missing_tags)}")
    if filters.min_similarity is not None:
        similarity = item.get("similarity")
        if isinstance(similarity, (int, float)) and similarity < filters.min_similarity:
            violations.append(f"similarity={similarity} < min_similarity={filters.min_similarity}")

    return violations


def _mean_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def _summarize_group(group: list[QueryEvaluationResult]) -> dict[str, Any]:
    positive = [r for r in group if not r.is_negative]
    negative = [r for r in group if r.is_negative]
    positive_ok = [r for r in positive if r.error is None]
    negative_ok = [r for r in negative if r.error is None]

    return {
        "total_queries": len(group),
        "positive_queries": len(positive),
        "positive_evaluated": len(positive_ok),
        "negative_queries": len(negative),
        "negative_evaluated": len(negative_ok),
        "error_count": sum(1 for r in group if r.error is not None),
        "passed_count": sum(1 for r in group if r.passed),
        "failed_count": sum(1 for r in group if not r.passed),
        "hit_rate_at_k": _mean_or_none(
            [r.hit_rate_at_k for r in positive_ok if r.hit_rate_at_k is not None]
        ),
        "recall_at_k": _mean_or_none(
            [r.recall_at_k for r in positive_ok if r.recall_at_k is not None]
        ),
        "precision_at_k": _mean_or_none(
            [r.precision_at_k for r in positive_ok if r.precision_at_k is not None]
        ),
        "mrr": _mean_or_none([r.mrr for r in positive_ok if r.mrr is not None]),
        "ndcg_at_k": _mean_or_none(
            [r.ndcg_at_k for r in positive_ok if r.ndcg_at_k is not None]
        ),
        "negative_accuracy": _mean_or_none(
            [r.negative_accuracy for r in negative_ok if r.negative_accuracy is not None]
        ),
        "false_positive_rate": _mean_or_none(
            [r.false_positive for r in negative_ok if r.false_positive is not None]
        ),
        "filter_violation_queries": sum(1 for r in group if r.filter_violations),
    }


def _evaluate_single_query(
    client: httpx.Client,
    config: EvalConfig,
    repository_id: str,
    query_case: EvaluationQuery,
    default_top_k: int,
) -> QueryEvaluationResult:
    effective_top_k = query_case.top_k if query_case.top_k is not None else default_top_k
    payload: dict[str, Any] = {
        "query": query_case.query,
        "repository_id": repository_id,
        "top_k": effective_top_k,
        "min_similarity": config.default_min_similarity,
    }
    if query_case.filters is not None:
        payload.update(query_case.filters.to_request_payload())

    expected_ids = [str(mid) for mid in query_case.expected_memory_ids]
    result = QueryEvaluationResult(
        id=query_case.id,
        query=query_case.query,
        category=query_case.category.value,
        answerability=query_case.answerability,
        is_negative=query_case.is_negative,
        top_k=effective_top_k,
        filters=query_case.filters.to_request_payload() if query_case.filters else None,
        expected_memory_ids=expected_ids,
    )

    start = time.perf_counter()
    try:
        response = client.post(config.search_url, json=payload)
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
        result.latency_ms = elapsed_ms
        result.status_code = response.status_code
        response.raise_for_status()
        body = response.json()
    except httpx.HTTPStatusError as exc:
        result.error = f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
        result.failure_reasons.append("api_error")
        return result
    except (httpx.HTTPError, ValueError) as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
        if result.latency_ms is None:
            result.latency_ms = elapsed_ms
        result.error = f"{type(exc).__name__}: {exc}"
        result.failure_reasons.append("api_error")
        return result

    raw_items = body.get("results")
    if not isinstance(raw_items, list):
        result.error = "Invalid API response: missing 'results' list."
        result.failure_reasons.append("api_error")
        return result

    retrieved_ids: list[str] = []
    similarity_scores: list[float] = []
    violations: list[dict[str, Any]] = []

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        memory = item.get("memory") or {}
        mem_id = str(memory.get("id", ""))
        retrieved_ids.append(mem_id)
        similarity = item.get("similarity")
        similarity_scores.append(float(similarity) if isinstance(similarity, (int, float)) else 0.0)
        item_violations = _check_filter_violations(item, query_case.filters)
        if item_violations:
            violations.append({"memory_id": mem_id, "violations": item_violations})

    result.retrieved_memory_ids = retrieved_ids
    result.similarity_scores = similarity_scores
    result.filter_violations = violations

    metrics = evaluate_query_metrics(
        retrieved_ids=retrieved_ids,
        expected_ids=expected_ids,
        relevance_grades=query_case.resolved_relevance_grades(),
        is_negative=query_case.is_negative,
        k=effective_top_k,
    )
    result.hit_rate_at_k = metrics.hit_rate_at_k
    result.recall_at_k = metrics.recall_at_k
    result.precision_at_k = metrics.precision_at_k
    result.mrr = metrics.mrr
    result.ndcg_at_k = metrics.ndcg_at_k
    result.negative_accuracy = metrics.negative_accuracy
    result.false_positive = metrics.false_positive

    if query_case.is_negative:
        if metrics.negative_accuracy != 1.0:
            result.failure_reasons.append("false_positive_on_negative_query")
    elif metrics.recall_at_k is not None and metrics.recall_at_k < 1.0:
        result.failure_reasons.append("incomplete_recall")

    if violations:
        result.failure_reasons.append("metadata_filter_violation")

    result.passed = len(result.failure_reasons) == 0
    return result


def evaluate_dataset(
    dataset: EvaluationDataset,
    config: EvalConfig,
    *,
    repository_id: str | None = None,
    top_k: int | None = None,
    dataset_file: str | None = None,
    client: httpx.Client | None = None,
) -> EvaluationReport:
    """Run all queries in a dataset against the RepoMind search API and build a report."""
    effective_repo_id = repository_id or dataset.repository_id
    effective_top_k = top_k if top_k is not None else config.default_top_k
    timestamp = datetime.now(UTC).isoformat()

    owns_client = client is None
    http_client = client or httpx.Client(timeout=config.timeout_seconds)
    try:
        query_results = [
            _evaluate_single_query(
                client=http_client,
                config=config,
                repository_id=effective_repo_id,
                query_case=q,
                default_top_k=effective_top_k,
            )
            for q in dataset.queries
        ]
    finally:
        if owns_client:
            http_client.close()

    by_category: dict[str, list[QueryEvaluationResult]] = {}
    for res in query_results:
        by_category.setdefault(res.category, []).append(res)

    category_metrics = {
        cat: _summarize_group(items) for cat, items in sorted(by_category.items())
    }
    latencies = [r.latency_ms for r in query_results if r.latency_ms is not None]
    failed_cases = [r for r in query_results if not r.passed]

    return EvaluationReport(
        timestamp=timestamp,
        dataset_name=dataset.dataset_name,
        dataset_file=dataset_file,
        repository_id=effective_repo_id,
        top_k=effective_top_k,
        config=config.model_dump(mode="json"),
        summary=_summarize_group(query_results),
        category_metrics=category_metrics,
        latency=compute_latency_stats(latencies),
        failed_cases=failed_cases,
        results=query_results,
    )
