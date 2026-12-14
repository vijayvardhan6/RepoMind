"""FastAPI application factory, lifecycle management, and middleware."""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response

from repomind.api.error_handlers import register_exception_handlers
from repomind.api.v1.health import router as health_router
from repomind.api.v1.router import api_v1_router
from repomind.core.config import Settings, get_settings
from repomind.core.logging import configure_logging, request_id_ctx
from repomind.db.session import (
    check_database_health,
    create_db_engine,
    create_session_factory,
    ensure_database_exists,
    run_startup_migrations,
)
from repomind.embeddings.factory import create_embedding_provider

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and shutdown resources."""
    settings: Settings = getattr(app.state, "settings", None) or get_settings()
    app.state.settings = settings
    if not hasattr(app.state, "readiness_probes"):
        app.state.readiness_probes = []

    configure_logging(level=settings.log_level, log_format=settings.log_format)

    db_engine = None
    if settings.database_url:
        if settings.auto_migrate:
            await ensure_database_exists(settings)
        db_engine = create_db_engine(settings)
        if settings.auto_migrate:
            await run_startup_migrations(db_engine)
        app.state.db_engine = db_engine
        app.state.db_session_factory = create_session_factory(db_engine)

        async def _db_probe():
            return await check_database_health(db_engine)

        app.state.readiness_probes.append(_db_probe)

    app.state.embedding_provider = create_embedding_provider(settings)

    logger.info(
        "Starting %s v%s in %s environment",
        settings.app_name,
        settings.app_version,
        settings.env,
    )

    try:
        yield
    finally:
        if db_engine is not None:
            await db_engine.dispose()
        logger.info("Shutting down %s", settings.app_name)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or get_settings()

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        debug=resolved_settings.debug,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.readiness_probes = []

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_ctx.set(req_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            return response
        finally:
            request_id_ctx.reset(token)

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_v1_router)

    return app


app = create_app()
