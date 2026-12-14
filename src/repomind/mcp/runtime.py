"""Runtime dependencies, lifespan management, and error mapping for the RepoMind MCP server."""

from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from repomind.core.config import Settings, get_settings
from repomind.core.exceptions import (
    DomainValidationError,
    RepoMindError,
    ServiceUnavailableError,
)
from repomind.core.logging import configure_logging
from repomind.db.session import create_db_engine, create_session_factory
from repomind.embeddings.base import EmbeddingProvider
from repomind.embeddings.factory import create_embedding_provider
from repomind.repositories.memory_repo import MemoryRepository
from repomind.schemas.memory import validate_repository_id
from repomind.services.embedding_service import EmbeddingService
from repomind.services.memory_service import MemoryService
from repomind.services.search_service import SemanticSearchService

logger = logging.getLogger(__name__)


@dataclass
class MCPRuntime:
    """Shared resources initialized once for the MCP server lifespan."""

    settings: Settings
    db_engine: AsyncEngine | None
    session_factory: async_sessionmaker[AsyncSession] | None
    embedding_provider: EmbeddingProvider
    pinned_repository_id: str | None = None


def build_lifespan(settings: Settings | None = None):
    """Create an async lifespan context manager for FastMCP."""

    @asynccontextmanager
    async def mcp_lifespan(_server: FastMCP[MCPRuntime]) -> AsyncIterator[MCPRuntime]:
        resolved_settings = settings or get_settings()
        configure_logging(
            level=resolved_settings.log_level,
            log_format=resolved_settings.log_format,
            stream=sys.stderr,
        )

        pinned_repo: str | None = None
        if resolved_settings.mcp_repository_id:
            pinned_repo = validate_repository_id(resolved_settings.mcp_repository_id)

        db_engine: AsyncEngine | None = None
        session_factory: async_sessionmaker[AsyncSession] | None = None
        if resolved_settings.database_url:
            db_engine = create_db_engine(resolved_settings)
            session_factory = create_session_factory(db_engine)
        else:
            logger.warning(
                "REPOMIND_DATABASE_URL is not configured; MCP memory tools will return an error."
            )

        embedding_provider = create_embedding_provider(resolved_settings)
        logger.info(
            "Starting RepoMind MCP server (env=%s, pinned_repo=%s)",
            resolved_settings.env,
            pinned_repo or "none",
        )

        runtime = MCPRuntime(
            settings=resolved_settings,
            db_engine=db_engine,
            session_factory=session_factory,
            embedding_provider=embedding_provider,
            pinned_repository_id=pinned_repo,
        )
        try:
            yield runtime
        finally:
            if db_engine is not None:
                await db_engine.dispose()
            logger.info("Shutting down RepoMind MCP server")

    return mcp_lifespan


def require_session_factory(runtime: MCPRuntime) -> async_sessionmaker[AsyncSession]:
    """Return the configured async session factory or raise ServiceUnavailableError."""
    if runtime.session_factory is None:
        raise ServiceUnavailableError(
            "Database is not configured. Set REPOMIND_DATABASE_URL to use RepoMind MCP tools."
        )
    return runtime.session_factory


def enforce_repository_scope(runtime: MCPRuntime, repository_id: str) -> str:
    """Validate repository_id and enforce optional server-level repository pinning."""
    try:
        normalized = validate_repository_id(repository_id)
    except ValueError as exc:
        raise DomainValidationError(str(exc)) from exc

    if runtime.pinned_repository_id is not None and normalized != runtime.pinned_repository_id:
        raise DomainValidationError(
            f"Access denied: this MCP server is scoped to repository "
            f"'{runtime.pinned_repository_id}'."
        )
    return normalized


def parse_memory_uuid(memory_id: str) -> UUID:
    """Parse a memory UUID string into a UUID object or raise DomainValidationError."""
    try:
        return UUID(memory_id.strip())
    except (ValueError, AttributeError) as exc:
        raise DomainValidationError(
            f"Invalid memory_id '{memory_id}': must be a valid UUID."
        ) from exc


def create_services(
    session: AsyncSession,
    runtime: MCPRuntime,
) -> tuple[MemoryService, SemanticSearchService]:
    """Instantiate RepoMind application services for a single tool invocation."""
    repo = MemoryRepository(session=session)
    embedding_service = EmbeddingService(provider=runtime.embedding_provider)
    return (
        MemoryService(repository=repo, embedding_service=embedding_service),
        SemanticSearchService(repository=repo, embedding_service=embedding_service),
    )


def translate_mcp_error(exc: Exception) -> ToolError:
    """Map domain, validation, database, and unexpected errors to safe MCP ToolErrors."""
    if isinstance(exc, ToolError):
        return exc
    if isinstance(exc, RepoMindError):
        return ToolError(exc.message)
    if isinstance(exc, ValidationError):
        first_error = exc.errors()[0] if exc.errors() else None
        if first_error:
            loc = ".".join(str(part) for part in first_error.get("loc", ()))
            msg = first_error.get("msg", "Invalid tool arguments.")
            detail = f"Invalid argument '{loc}': {msg}" if loc else f"Invalid arguments: {msg}"
            return ToolError(detail)
        return ToolError("Invalid tool arguments.")
    if isinstance(exc, (SQLAlchemyError, OSError, ConnectionError)):
        logger.error("Database or I/O error in MCP tool: %s", type(exc).__name__)
        return ToolError("Database operation failed. Verify PostgreSQL connectivity and try again.")
    logger.exception("Unexpected error in MCP tool")
    return ToolError("An unexpected internal error occurred while executing the tool.")
