"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the RepoMind service.

    All values can be overridden via environment variables prefixed with ``REPOMIND_``.
    """

    model_config = SettingsConfigDict(
        env_prefix="REPOMIND_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "RepoMind"
    app_version: str = "0.1.0"
    env: Literal["development", "test", "production"] = "development"
    debug: bool = False

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)

    # Database configuration (optional in test/liveness mode; required for DB operations)
    database_url: str | None = None
    auto_migrate: bool = True
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1, le=300)
    db_echo: bool = False

    # Embedding provider and vector dimension configuration
    embedding_provider: str = "google"
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = Field(default=1536, ge=1, le=4096)
    google_api_key: str | None = None
    embedding_timeout_seconds: float = Field(default=15.0, ge=0.1, le=300.0)
    embedding_max_retries: int = Field(default=3, ge=0, le=10)
    embedding_retry_backoff_seconds: float = Field(default=0.5, ge=0.0, le=30.0)

    # Optional MCP repository pinning (enforces single-repository isolation when set)
    mcp_repository_id: str | None = None


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
