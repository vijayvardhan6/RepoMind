"""Shared Pydantic request and response conventions."""

from datetime import datetime
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class BaseSchema(BaseModel):
    """Base schema enforcing consistent serialization and input normalization."""

    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        str_strip_whitespace=True,
    )


class ErrorDetail(BaseSchema):
    """Structured error payload returned by centralized exception handlers."""

    code: str
    message: str
    details: dict[str, Any] | list[Any] | None = None
    request_id: str | None = None


class ErrorResponse(BaseSchema):
    """Top-level error envelope."""

    error: ErrorDetail


class HealthResponse(BaseSchema):
    """Liveness probe response."""

    status: Literal["ok"] = "ok"
    service: str
    version: str
    env: str
    timestamp: datetime


class ReadinessCheck(BaseSchema):
    """Individual dependency readiness status."""

    name: str
    healthy: bool
    detail: str | None = None


class ReadinessResponse(BaseSchema):
    """Readiness probe response summarizing dependency checks."""

    status: Literal["ready", "not_ready"]
    checks: list[ReadinessCheck] = Field(default_factory=list)


class PaginatedResponse[T](BaseSchema):
    """Standard pagination envelope for list endpoints."""

    items: list[T]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
