"""Unit tests for query analysis, historical intent detection, and lexical expansion."""

from __future__ import annotations

from repomind.services.query_analysis import analyze_query


def test_analyze_why_instead_of_query_detects_origin_intent() -> None:
    analysis = analyze_query(
        "Why was the Redis timeout retry behavior implemented instead of terminating the worker?"
    )
    assert analysis.is_historical is True
    assert analysis.prefers_origin is True
    assert "redis" in analysis.keywords
    assert "timeout" in analysis.keywords
    assert "retry" in analysis.keywords
    assert "worker" in analysis.keywords
    assert "exit" in analysis.fts_terms
    assert "backoff" in analysis.fts_terms
    assert "motivation" in analysis.fts_terms
    assert "original motivation" in analysis.expanded_query
    tsq = analysis.build_or_tsquery()
    assert "redis" in tsq
    assert " | " in tsq


def test_analyze_historical_archetypes() -> None:
    origin_queries = [
        "Which PR originally introduced this behavior?",
        "What problem was the implementation solving?",
        "What previous decisions influenced the current implementation?",
    ]
    for q in origin_queries:
        res = analyze_query(q)
        assert res.is_historical is True
        assert res.prefers_origin is True

    issue_res = analyze_query("Which subsequent issues identified limitations?")
    assert issue_res.is_historical is True
    assert issue_res.prefers_issues is True
    assert "limitations" in issue_res.fts_terms


def test_analyze_extracts_external_refs_and_snake_case() -> None:
    analysis = analyze_query("How does PR #2526 interact with max_idle_time in issue 2598?")
    assert "2526" in analysis.external_refs
    assert "2598" in analysis.external_refs
    assert "max_idle_time" in analysis.keywords
    assert "idle" in analysis.fts_terms
    assert "time" in analysis.fts_terms


def test_analyze_non_historical_query_preserves_text() -> None:
    query = "Redis key namespace collision for rate limits"
    analysis = analyze_query(query)
    assert analysis.is_historical is False
    assert analysis.prefers_origin is False
    assert analysis.prefers_issues is False
    assert analysis.expanded_query == query
