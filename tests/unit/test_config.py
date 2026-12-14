"""Unit tests for environment-based configuration."""

import pytest
from pydantic import ValidationError

from repomind.core.config import Settings, get_settings


def test_settings_defaults_without_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "REPOMIND_ENV",
        "REPOMIND_DEBUG",
        "REPOMIND_LOG_LEVEL",
        "REPOMIND_LOG_FORMAT",
        "REPOMIND_PORT",
        "REPOMIND_DATABASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=None)
    assert settings.app_name == "RepoMind"
    assert settings.env == "development"
    assert settings.debug is False
    assert settings.log_level == "INFO"
    assert settings.log_format == "json"
    assert settings.port == 8000
    assert settings.database_url is None


def test_settings_loads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMIND_ENV", "production")
    monkeypatch.setenv("REPOMIND_DEBUG", "true")
    monkeypatch.setenv("REPOMIND_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("REPOMIND_LOG_FORMAT", "console")
    monkeypatch.setenv("REPOMIND_PORT", "9090")
    monkeypatch.setenv("REPOMIND_DATABASE_URL", "postgresql+asyncpg://user:pass@db:5432/repomind")

    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.env == "production"
        assert settings.debug is True
        assert settings.log_level == "WARNING"
        assert settings.log_format == "console"
        assert settings.port == 9090
        assert settings.database_url == "postgresql+asyncpg://user:pass@db:5432/repomind"
    finally:
        get_settings.cache_clear()


def test_settings_rejects_invalid_port() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, port=70000)
