"""Query analysis, historical intent detection, and lexical expansion for retrieval."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "their",
        "there",
        "these",
        "this",
        "those",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
    }
)

_ORIGIN_PHRASES = (
    "why",
    "rationale",
    "reason",
    "motivation",
    "originally",
    "introduced",
    "instead of",
    "what problem",
    "which pr",
    "pull request",
    "previous decision",
    "previous decisions",
    "influenced",
    "design decision",
    "historical",
    "history",
    "background",
)

_ISSUE_PHRASES = (
    "subsequent issue",
    "subsequent issues",
    "which issue",
    "limitation",
    "limitations",
    "incident",
    "incidents",
    "pitfall",
    "pitfalls",
    "regression",
    "bug",
    "failure",
    "outage",
)

# Lightweight domain-neutral synonyms for historical/rationale & lifecycle queries
_LEXICAL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "terminating": ("exit", "exiting", "status", "stop", "shutdown"),
    "terminate": ("exit", "exiting", "status", "stop", "shutdown"),
    "exit": ("terminating", "terminate", "status"),
    "retry": ("retries", "backoff", "recover", "recovery"),
    "retries": ("retry", "backoff", "recover", "recovery"),
    "backoff": ("retry", "retries", "timeout"),
    "timeout": ("timeouts", "timeouterror", "backoff"),
    "implemented": ("introduced", "added", "behavior"),
    "originally": ("motivation", "decision", "introduced"),
    "why": ("motivation", "rationale", "reason", "because"),
    "limitation": ("limitations", "outage", "issue", "constraint"),
    "limitations": ("limitation", "outage", "issue", "constraint"),
}

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")
_REF_RE = re.compile(r"(?:#|pr[-#\s]?|issue[-#\s]?)(\d{2,7})\b", re.IGNORECASE)
_CLI_FLAG_RE = re.compile(r"(?<![A-Za-z0-9_-])--[a-zA-Z][a-zA-Z0-9_-]*")
_SNAKE_OR_DUNDER_RE = re.compile(r"(?<![A-Za-z0-9_])[a-zA-Z_]*_[a-zA-Z0-9_]+(?![A-Za-z0-9_])")
_UPPER_IDENT_RE = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
_CAMEL_IDENT_RE = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b")


def extract_technical_identifiers(query: str) -> tuple[str, ...]:
    """Extract exact technical identifiers without stripping underscores, caps, or CLI flags.

    Preserves CLI flags (``--burst``, ``--with-scheduler``), dunder/snake_case symbols
    (``__main__``, ``first_seen``, ``result_ttl``), uppercase Redis/error tokens
    (``BLPOP``, ``WRONGTYPE``), and CamelCase class names (``CronScheduler``, ``NoSuchJobError``).
    """
    found: list[str] = []
    for pattern in (_CLI_FLAG_RE, _SNAKE_OR_DUNDER_RE, _UPPER_IDENT_RE, _CAMEL_IDENT_RE):
        for match in pattern.finditer(query):
            token = match.group(0)
            if len(token) >= 3 and token not in found:
                found.append(token)
    return tuple(found)


@dataclass(frozen=True)
class QueryAnalysis:
    """Structured interpretation of a natural-language retrieval query."""

    original_query: str
    expanded_query: str
    keywords: tuple[str, ...] = field(default_factory=tuple)
    fts_terms: tuple[str, ...] = field(default_factory=tuple)
    identifiers: tuple[str, ...] = field(default_factory=tuple)
    external_refs: tuple[str, ...] = field(default_factory=tuple)
    is_historical: bool = False
    prefers_origin: bool = False
    prefers_issues: bool = False

    def build_or_tsquery(self) -> str:
        """Build a safe PostgreSQL OR tsquery string from expanded lexical terms."""
        safe_terms = [
            re.sub(r"[^a-zA-Z0-9_]", "", term).lower()
            for term in self.fts_terms
        ]
        unique_terms = list(dict.fromkeys(t for t in safe_terms if len(t) >= 2))
        return " | ".join(unique_terms)

    def build_simple_tsquery(self) -> str:
        """Build an unstemmed PostgreSQL 'simple' OR tsquery from keywords and identifiers."""
        raw_terms = list(self.identifiers) + list(self.keywords)
        safe_terms: list[str] = []
        for term in raw_terms:
            # Strip leading dashes only for tsquery syntax; exact substring matching preserves them
            cleaned = re.sub(r"[^a-zA-Z0-9_]", "", term).lower()
            if len(cleaned) >= 2:
                safe_terms.append(cleaned)
        unique_terms = list(dict.fromkeys(safe_terms))
        return " | ".join(unique_terms)


def analyze_query(query: str) -> QueryAnalysis:
    """Analyze a search query for historical intent, provenance refs, and lexical terms."""
    cleaned = query.strip()
    lowered = cleaned.lower()

    prefers_origin = any(phrase in lowered for phrase in _ORIGIN_PHRASES)
    prefers_issues = any(phrase in lowered for phrase in _ISSUE_PHRASES)
    is_historical = prefers_origin or prefers_issues

    raw_tokens = [tok.lower() for tok in _TOKEN_RE.findall(cleaned)]
    keywords = tuple(
        dict.fromkeys(tok for tok in raw_tokens if len(tok) >= 2 and tok not in _STOPWORDS)
    )

    fts_list: list[str] = list(keywords)
    for tok in keywords:
        for syn in _LEXICAL_SYNONYMS.get(tok, ()):
            if syn not in fts_list:
                fts_list.append(syn)
    if prefers_origin:
        for term in ("motivation", "rationale"):
            if term not in fts_list:
                fts_list.append(term)
    if prefers_issues:
        for term in ("limitation", "issue"):
            if term not in fts_list:
                fts_list.append(term)

    # Split snake_case identifiers into sub-tokens for broader FTS matching
    for tok in keywords:
        if "_" in tok:
            for part in tok.split("_"):
                if len(part) >= 2 and part not in _STOPWORDS and part not in fts_list:
                    fts_list.append(part)

    refs = tuple(dict.fromkeys(match.group(1) for match in _REF_RE.finditer(cleaned)))
    identifiers = extract_technical_identifiers(cleaned)

    expansion_parts: list[str] = []
    if prefers_origin:
        expansion_parts.append("original motivation, design decision, PR rationale, problem solved")
    if prefers_issues:
        expansion_parts.append("subsequent issues, limitations, incidents, pitfalls")

    expanded_query = (
        f"{cleaned} ({'; '.join(expansion_parts)})" if expansion_parts else cleaned
    )

    return QueryAnalysis(
        original_query=cleaned,
        expanded_query=expanded_query,
        keywords=keywords,
        fts_terms=tuple(fts_list),
        identifiers=identifiers,
        external_refs=refs,
        is_historical=is_historical,
        prefers_origin=prefers_origin,
        prefers_issues=prefers_issues,
    )
