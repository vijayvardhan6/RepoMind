"""Pure functions for information retrieval and latency evaluation metrics.

Negative queries (queries with no expected relevant memories) are evaluated
separately via ``negative_accuracy`` (1.0 when zero memories are returned within
Top-K, else 0.0) and are explicitly excluded from Recall@K, Precision@K, MRR,
and nDCG@K.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class QueryMetricResult:
    """Computed metrics for a single evaluated query."""

    is_negative: bool
    hit_rate_at_k: float | None = None
    recall_at_k: float | None = None
    precision_at_k: float | None = None
    mrr: float | None = None
    ndcg_at_k: float | None = None
    negative_accuracy: float | None = None
    false_positive: float | None = None


def compute_hit_rate_at_k(
    retrieved_ids: list[str],
    expected_ids: set[str],
    k: int,
) -> float:
    """Return 1.0 if at least one expected relevant ID appears in top-K, else 0.0."""
    if not expected_ids or k <= 0:
        return 0.0
    return 1.0 if any(item_id in expected_ids for item_id in retrieved_ids[:k]) else 0.0


def compute_recall_at_k(
    retrieved_ids: list[str],
    expected_ids: set[str],
    k: int,
) -> float:
    """Fraction of expected relevant IDs present in the top-K retrieved results."""
    if not expected_ids or k <= 0:
        return 0.0
    top_k_ids = set(retrieved_ids[:k])
    return len(top_k_ids & expected_ids) / len(expected_ids)


def compute_precision_at_k(
    retrieved_ids: list[str],
    expected_ids: set[str],
    k: int,
) -> float:
    """Fraction of top-K slots occupied by expected relevant IDs."""
    if k <= 0:
        return 0.0
    top_k_ids = retrieved_ids[:k]
    hits = sum(1 for item_id in top_k_ids if item_id in expected_ids)
    return hits / k


def compute_mrr(
    retrieved_ids: list[str],
    expected_ids: set[str],
    k: int,
) -> float:
    """Reciprocal rank (1 / rank) of the first relevant result in top-K, else 0.0."""
    if not expected_ids or k <= 0:
        return 0.0
    for idx, item_id in enumerate(retrieved_ids[:k], start=1):
        if item_id in expected_ids:
            return 1.0 / idx
    return 0.0


def compute_ndcg_at_k(
    retrieved_ids: list[str],
    relevance_grades: dict[str, float],
    k: int,
) -> float:
    """Normalized Discounted Cumulative Gain at K using exponential gain ``(2^rel - 1)``.

    Falls back cleanly to 0.0 when no positive relevance grades exist or ``k <= 0``.
    """
    if not relevance_grades or k <= 0:
        return 0.0

    def _dcg(grades: list[float]) -> float:
        return sum(
            ((2.0**rel) - 1.0) / math.log2(idx + 1)
            for idx, rel in enumerate(grades, start=1)
            if rel > 0.0
        )

    observed_grades = [relevance_grades.get(item_id, 0.0) for item_id in retrieved_ids[:k]]
    ideal_grades = sorted((g for g in relevance_grades.values() if g > 0.0), reverse=True)[:k]
    idcg = _dcg(ideal_grades)
    if idcg == 0.0:
        return 0.0
    return _dcg(observed_grades) / idcg


def compute_negative_accuracy(retrieved_ids: list[str], k: int) -> float:
    """Return 1.0 when a negative query returns no memories within top-K, else 0.0."""
    return 1.0 if len(retrieved_ids[:k]) == 0 else 0.0


def evaluate_query_metrics(
    *,
    retrieved_ids: list[str],
    expected_ids: list[str],
    relevance_grades: dict[str, float],
    is_negative: bool,
    k: int,
) -> QueryMetricResult:
    """Compute metrics for either a positive or negative query."""
    if is_negative:
        neg_acc = compute_negative_accuracy(retrieved_ids, k)
        return QueryMetricResult(
            is_negative=True,
            negative_accuracy=neg_acc,
            false_positive=1.0 - neg_acc,
        )

    expected_set = set(expected_ids)
    grades = relevance_grades if relevance_grades else {eid: 1.0 for eid in expected_set}
    return QueryMetricResult(
        is_negative=False,
        hit_rate_at_k=compute_hit_rate_at_k(retrieved_ids, expected_set, k),
        recall_at_k=compute_recall_at_k(retrieved_ids, expected_set, k),
        precision_at_k=compute_precision_at_k(retrieved_ids, expected_set, k),
        mrr=compute_mrr(retrieved_ids, expected_set, k),
        ndcg_at_k=compute_ndcg_at_k(retrieved_ids, grades, k),
    )


def compute_percentile(values: list[float], percentile: float) -> float:
    """Compute percentile (0..100) using linear interpolation."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (percentile / 100.0) * (len(ordered) - 1)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def compute_latency_stats(latencies_ms: list[float]) -> dict[str, float | int]:
    """Compute count, min, avg, p95, and max latency statistics in milliseconds."""
    if not latencies_ms:
        return {
            "count": 0,
            "min_latency_ms": 0.0,
            "avg_latency_ms": 0.0,
            "p95_latency_ms": 0.0,
            "max_latency_ms": 0.0,
        }
    return {
        "count": len(latencies_ms),
        "min_latency_ms": round(min(latencies_ms), 3),
        "avg_latency_ms": round(sum(latencies_ms) / len(latencies_ms), 3),
        "p95_latency_ms": round(compute_percentile(latencies_ms, 95.0), 3),
        "max_latency_ms": round(max(latencies_ms), 3),
    }
