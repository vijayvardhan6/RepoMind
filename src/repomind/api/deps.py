"""FastAPI dependency injection providers."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from repomind.core.config import Settings, get_settings
from repomind.core.exceptions import ServiceUnavailableError
from repomind.embeddings.base import EmbeddingProvider
from repomind.embeddings.factory import create_embedding_provider
from repomind.repositories.memory_repo import MemoryRepository
from repomind.services.embedding_service import EmbeddingService
from repomind.services.health_service import HealthService, ReadinessProbe
from repomind.services.memory_service import MemoryService
from repomind.services.ranking import RetrievalConfig
from repomind.services.search_service import SemanticSearchService


def get_app_settings(request: Request) -> Settings:
    """Return Settings from app state if initialized, else load cached defaults."""
    state_settings = getattr(request.app.state, "settings", None)
    if isinstance(state_settings, Settings):
        return state_settings
    return get_settings()


def get_readiness_probes(request: Request) -> list[ReadinessProbe]:
    """Return registered readiness probes from app state."""
    probes = getattr(request.app.state, "readiness_probes", None)
    if isinstance(probes, list):
        return probes
    return []


def get_health_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    probes: Annotated[list[ReadinessProbe], Depends(get_readiness_probes)],
) -> HealthService:
    """Construct HealthService for liveness and readiness endpoints."""
    return HealthService(settings=settings, probes=probes)


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an async database session scoped to a single request."""
    session_factory = getattr(request.app.state, "db_session_factory", None)
    if session_factory is None:
        raise ServiceUnavailableError("Database is not configured for this service instance.")
    async with session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_embedding_provider(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> EmbeddingProvider:
    """Return EmbeddingProvider from app state if initialized, else create from settings."""
    provider = getattr(request.app.state, "embedding_provider", None)
    if provider is not None:
        return provider
    return create_embedding_provider(settings)


def get_embedding_service(
    provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
) -> EmbeddingService:
    """Construct EmbeddingService for document and query embedding generation."""
    return EmbeddingService(provider=provider)


def get_memory_repository(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> MemoryRepository:
    """Construct MemoryRepository bound to the request database session."""
    return MemoryRepository(
        session=session,
        retrieval_config=RetrievalConfig.from_settings(settings),
    )


def get_memory_service(
    repository: Annotated[MemoryRepository, Depends(get_memory_repository)],
    embedding_service: Annotated[EmbeddingService, Depends(get_embedding_service)],
) -> MemoryService:
    """Construct MemoryService for memory management endpoints."""
    return MemoryService(repository=repository, embedding_service=embedding_service)


def get_search_service(
    repository: Annotated[MemoryRepository, Depends(get_memory_repository)],
    embedding_service: Annotated[EmbeddingService, Depends(get_embedding_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SemanticSearchService:
    """Construct SemanticSearchService for semantic retrieval endpoints."""
    return SemanticSearchService(
        repository=repository,
        embedding_service=embedding_service,
        retrieval_config=RetrievalConfig.from_settings(settings),
    )
