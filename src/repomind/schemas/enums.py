"""Canonical domain enumerations for memory types, lifecycle states, scopes, and provenance."""

from enum import StrEnum


class MemoryType(StrEnum):
    """Supported engineering memory categories."""

    DECISION = "decision"
    CONSTRAINT = "constraint"
    INCIDENT = "incident"
    PATTERN = "pattern"
    PITFALL = "pitfall"
    DEPENDENCY = "dependency"
    OPERATIONAL_KNOWLEDGE = "operational_knowledge"


class MemoryStatus(StrEnum):
    """Lifecycle states for a canonical memory record."""

    PENDING = "pending"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    DEPRECATED = "deprecated"
    REJECTED = "rejected"


class MemoryScope(StrEnum):
    """Visibility and applicability scope of a memory."""

    PERSONAL = "personal"
    REPOSITORY = "repository"
    ORGANIZATION = "organization"


class SourceRefType(StrEnum):
    """Supported provenance source reference types."""

    PULL_REQUEST = "pull_request"
    INCIDENT = "incident"
    COMMIT = "commit"
    ISSUE = "issue"
    DOCUMENT = "document"
    MANUAL_NOTE = "manual_note"


class EmbeddingStatus(StrEnum):
    """Generation status of a stored memory embedding."""

    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"


class EmbeddingTaskType(StrEnum):
    """Provider-independent embedding task types."""

    RETRIEVAL_DOCUMENT = "RETRIEVAL_DOCUMENT"
    RETRIEVAL_QUERY = "RETRIEVAL_QUERY"


class FeedbackType(StrEnum):
    """Supported quality feedback categories for repository memories."""

    STALE = "stale"
    IRRELEVANT = "irrelevant"
    INCORRECT = "incorrect"
    CONFLICTING = "conflicting"
