"""Shared pytest fixtures for unit and integration tests."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from repomind.core.config import Settings
from repomind.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Return isolated test settings without reading local .env files."""
    return Settings(
        _env_file=None,
        env="test",
        debug=True,
        log_level="DEBUG",
        log_format="json",
    )


@pytest.fixture
async def client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to a fresh FastAPI app."""
    app = create_app(settings=test_settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
        ) as async_client,
    ):
        yield async_client
