"""Async SQLAlchemy engine, session factory, and database readiness checks."""

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from repomind.core.config import Settings
from repomind.schemas.common import ReadinessCheck

logger = logging.getLogger(__name__)
_SAFE_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


def create_db_engine(settings: Settings) -> AsyncEngine:
    """Create a configured async SQLAlchemy engine from application settings."""
    if not settings.database_url:
        raise ValueError(
            "REPOMIND_DATABASE_URL is not configured; cannot create database engine."
        )

    return create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_pre_ping=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to the given engine."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        autoflush=False,
        expire_on_commit=False,
    )


@asynccontextmanager
async def session_scope(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Provide a transactional async session scope with automatic rollback on error."""
    async with session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def check_database_health(engine: AsyncEngine) -> ReadinessCheck:
    """Verify PostgreSQL connectivity and that the pgvector extension is installed."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            ext_result = await conn.execute(
                text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            )
            has_pgvector = ext_result.scalar_one_or_none() is not None
        if not has_pgvector:
            return ReadinessCheck(
                name="postgres",
                healthy=False,
                detail="pgvector extension is not installed",
            )
        return ReadinessCheck(name="postgres", healthy=True, detail="connected (pgvector ready)")
    except Exception as exc:
        return ReadinessCheck(name="postgres", healthy=False, detail=str(exc))


async def ensure_database_exists(settings: Settings) -> None:
    """Create the target PostgreSQL database if it does not already exist."""
    if not settings.database_url:
        return

    url = make_url(settings.database_url)
    db_name = url.database
    if not db_name or db_name == "postgres" or not _SAFE_DB_NAME_RE.match(db_name):
        return

    admin_url = url.set(database="postgres")
    admin_engine = create_async_engine(
        admin_url,
        isolation_level="AUTOCOMMIT",
        pool_pre_ping=True,
    )
    try:
        async with admin_engine.connect() as conn:
            exists = (
                await conn.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"),
                    {"name": db_name},
                )
            ).scalar_one_or_none()
            if exists is None:
                await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
                logger.info("Created PostgreSQL database '%s'", db_name)
    finally:
        await admin_engine.dispose()


def _run_alembic_upgrade(connection: Connection, cfg: Config) -> None:
    cfg.attributes["connection"] = connection
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


async def run_startup_migrations(engine: AsyncEngine) -> None:
    """Apply pending Alembic migrations on application startup."""
    alembic_ini = Path(__file__).resolve().parents[3] / "alembic.ini"
    cfg = Config(str(alembic_ini))
    async with engine.begin() as conn:
        await conn.run_sync(_run_alembic_upgrade, cfg)
    logger.info("Database migrations are up to date")
