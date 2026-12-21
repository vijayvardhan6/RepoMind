"""Unit tests for the lightweight RepoMind retrieval evaluation framework."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from evaluation.datasets import (
    EvaluationDataset,
    EvaluationQuery,
    QueryCategory,
    load_dataset,
)
from evaluation.metrics import (
    compute_latency_stats,
    compute_mrr,
    compute_ndcg_at_k,
    compute_negative_accuracy,
    compute_precision_at_k,
    compute_recall_at_k,
    evaluate_query_metrics,
)
from evaluation.runners import (
    EvalConfig,
    evaluate_dataset,
    format_terminal_summary,
    load_config,
    save_report,
)
from pydantic import ValidationError

ID_1 = "00000000-0000-0000-0000-000000000001"
ID_2 = "00000000-0000-0000-0000-000000000002"
ID_3 = "00000000-0000-0000-0000-000000000003"
ID_OTHER = "00000000-0000-0000-0000-000000000099"


def _make_search_item(
    mem_id: str,
    similarity: float = 0.85,
    *,
    service_name: str = "search",
    memory_type: str = "decision",
    status: str = "active",
    scope: str = "repository",
    tags: list[str] | None = None,
) -> dict[str, object]:
    return {
        "memory": {
            "id": mem_id,
            "service_name": service_name,
            "module_name": "retrieval",
            "memory_type": memory_type,
            "status": status,
            "scope": scope,
            "tags": tags or ["pgvector"],
        },
        "similarity": similarity,
        "match_reasons": ["semantic"],
    }


def test_example_dataset_and_config_are_valid() -> None:
    config = load_config(Path("evaluation/config.yaml"))
    assert config.search_url == "http://localhost:8000/api/v1/memories/search"
    assert config.default_top_k == 10

    dataset = load_dataset(Path("evaluation/datasets/example_repo.json"))
    assert dataset.dataset_name == "example_repo_template"
    assert len(dataset.queries) >= 4
    assert any(q.is_negative for q in dataset.queries)


def test_dataset_validation_rules() -> None:
    with pytest.raises(ValidationError, match="expected_memory_ids"):
        EvaluationQuery(
            id="bad-neg",
            query="Should return nothing",
            category=QueryCategory.NEGATIVE_RETRIEVAL,
            expected_memory_ids=[UUID(ID_1)],
        )

    with pytest.raises(ValidationError, match="Duplicate query IDs"):
        EvaluationDataset(
            dataset_name="dup_test",
            repository_id="org/repo",
            queries=[
                EvaluationQuery(
                    id="q1",
                    query="First",
                    category=QueryCategory.DIRECT_RETRIEVAL,
                    expected_memory_ids=[UUID(ID_1)],
                ),
                EvaluationQuery(
                    id="q1",
                    query="Duplicate",
                    category=QueryCategory.NEGATIVE_RETRIEVAL,
                ),
            ],
        )


def test_retrieval_metrics_calculations() -> None:
    retrieved = [ID_OTHER, ID_1, ID_2]
    expected = {ID_1, ID_2}

    assert compute_recall_at_k(retrieved, expected, k=3) == 1.0
    assert compute_recall_at_k(retrieved, expected, k=2) == 0.5
    assert compute_precision_at_k(retrieved, expected, k=3) == pytest.approx(2 / 3)
    assert compute_mrr(retrieved, expected, k=3) == pytest.approx(0.5)
    assert compute_mrr([ID_OTHER], expected, k=3) == 0.0

    # Graded nDCG@K favors higher grade ranked earlier.
    grades = {ID_1: 3.0, ID_2: 1.0}
    ideal_ndcg = compute_ndcg_at_k([ID_1, ID_2, ID_OTHER], grades, k=3)
    swapped_ndcg = compute_ndcg_at_k([ID_2, ID_1, ID_OTHER], grades, k=3)
    assert ideal_ndcg == pytest.approx(1.0)
    assert 0.0 < swapped_ndcg < 1.0

    assert compute_negative_accuracy([], k=5) == 1.0
    assert compute_negative_accuracy([ID_1], k=5) == 0.0

    neg_metrics = evaluate_query_metrics(
        retrieved_ids=[],
        expected_ids=[],
        relevance_grades={},
        is_negative=True,
        k=5,
    )
    assert neg_metrics.is_negative is True
    assert neg_metrics.negative_accuracy == 1.0
    assert neg_metrics.recall_at_k is None
    assert neg_metrics.precision_at_k is None
    assert neg_metrics.mrr is None
    assert neg_metrics.ndcg_at_k is None


def test_latency_stats_and_p95() -> None:
    stats = compute_latency_stats([10.0, 20.0, 30.0, 40.0, 50.0])
    assert stats["count"] == 5
    assert stats["min_latency_ms"] == 10.0
    assert stats["avg_latency_ms"] == 30.0
    assert stats["max_latency_ms"] == 50.0
    assert stats["p95_latency_ms"] == pytest.approx(48.0)

    empty = compute_latency_stats([])
    assert empty["count"] == 0
    assert empty["avg_latency_ms"] == 0.0


def test_evaluate_dataset_handles_hits_negatives_filter_violations_and_errors(
    tmp_path: Path,
) -> None:
    captured_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(payload)
        q = payload["query"]
        if q == "direct hit":
            return httpx.Response(200, json={"results": [_make_search_item(ID_1, 0.92)]})
        if q == "filter mismatch":
            return httpx.Response(
                200,
                json={"results": [_make_search_item(ID_2, 0.80, service_name="billing")]},
            )
        if q == "negative clean":
            return httpx.Response(200, json={"results": []})
        if q == "negative false positive":
            return httpx.Response(200, json={"results": [_make_search_item(ID_3, 0.75)]})
        if q == "server error":
            return httpx.Response(502, text="embedding provider unavailable")
        raise AssertionError(f"Unexpected query: {q}")

    dataset = EvaluationDataset(
        dataset_name="unit_eval",
        repository_id="org/default-repo",
        queries=[
            EvaluationQuery(
                id="q1",
                query="direct hit",
                category=QueryCategory.DIRECT_RETRIEVAL,
                expected_memory_ids=[UUID(ID_1)],
            ),
            EvaluationQuery(
                id="q2",
                query="filter mismatch",
                category=QueryCategory.METADATA_FILTER,
                expected_memory_ids=[UUID(ID_2)],
                filters={"service_name": "search"},
            ),
            EvaluationQuery(
                id="q3",
                query="negative clean",
                category=QueryCategory.NEGATIVE_RETRIEVAL,
            ),
            EvaluationQuery(
                id="q4",
                query="negative false positive",
                category=QueryCategory.NEGATIVE_RETRIEVAL,
            ),
            EvaluationQuery(
                id="q5",
                query="server error",
                category=QueryCategory.SEMANTIC_RETRIEVAL,
                expected_memory_ids=[UUID(ID_3)],
            ),
        ],
    )
    config = EvalConfig(api_base_url="http://testserver", default_top_k=5)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = evaluate_dataset(
            dataset,
            config,
            repository_id="org/override-repo",
            top_k=4,
            dataset_file="unit_eval.json",
            client=client,
        )

    assert all(p["repository_id"] == "org/override-repo" for p in captured_payloads)
    assert all(p["top_k"] == 4 for p in captured_payloads)

    summary = report.summary
    assert summary["total_queries"] == 5
    assert summary["positive_queries"] == 3
    assert summary["positive_evaluated"] == 2  # q5 errored, excluded from metric average
    assert summary["negative_queries"] == 2
    assert summary["negative_evaluated"] == 2
    assert summary["error_count"] == 1
    assert summary["recall_at_k"] == pytest.approx(1.0)
    assert summary["negative_accuracy"] == pytest.approx(0.5)
    assert summary["filter_violation_queries"] == 1
    assert summary["passed_count"] == 2
    assert summary["failed_count"] == 3

    failed_ids = [fc.id for fc in report.failed_cases]
    assert failed_ids == ["q2", "q4", "q5"]

    saved_path = save_report(report, tmp_path / "results")
    assert saved_path.is_file()
    saved_data = json.loads(saved_path.read_text(encoding="utf-8"))
    assert saved_data["repository_id"] == "org/override-repo"
    assert saved_data["top_k"] == 4
    assert saved_data["dataset_name"] == "unit_eval"

    terminal_text = format_terminal_summary(report, saved_path=saved_path)
    assert "RepoMind Retrieval Evaluation: unit_eval" in terminal_text
    assert "Recall@K" in terminal_text
    assert "Neg Acc" in terminal_text
    assert "p95" in terminal_text
