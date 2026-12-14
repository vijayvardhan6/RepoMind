"""Domain exception hierarchy mapped to HTTP responses at the API boundary."""

from typing import Any


class RepoMindError(Exception):
    """Base exception for all domain and application errors."""

    status_code: int = 500
    code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details


class NotFoundError(RepoMindError):
    """Raised when a requested resource does not exist."""

    status_code = 404
    code = "not_found"


class ConflictError(RepoMindError):
    """Raised when an operation violates current resource state or uniqueness."""

    status_code = 409
    code = "conflict"


class DomainValidationError(RepoMindError):
    """Raised when domain invariants are violated outside schema parsing."""

    status_code = 422
    code = "validation_error"


class ServiceUnavailableError(RepoMindError):
    """Raised when a required downstream dependency is unavailable."""

    status_code = 503
    code = "service_unavailable"


class MemoryNotFoundError(NotFoundError):
    """Raised when a requested memory record does not exist in the repository."""

    code = "memory_not_found"


class InvalidLifecycleTransitionError(ConflictError):
    """Raised when a memory lifecycle transition or mutation is not permitted."""

    code = "invalid_lifecycle_transition"


class ProvenanceRequiredError(DomainValidationError):
    """Raised when an active memory lacks required source provenance."""

    code = "provenance_required"


class EmbeddingProviderError(ServiceUnavailableError):
    """Raised when an external embedding provider fails, times out, or returns invalid data."""

    status_code = 502
    code = "embedding_provider_error"
