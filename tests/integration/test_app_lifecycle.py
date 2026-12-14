"""Integration tests for FastAPI lifecycle, health probes, middleware, and error handling."""

from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from repomind.core.config import Settings
from repomind.core.exceptions import NotFoundError
from repomind.main import create_app
from repomind.schemas.common import ReadinessCheck


async def test_health_endpoint_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "RepoMind"
    assert body["env"] == "test"
    assert "timestamp" in body


async def test_request_id_is_generated_and_propagated(client: AsyncClient) -> None:
    generated = await client.get("/health")
    assert "X-Request-ID" in generated.headers
    assert generated.headers["X-Request-ID"]

    propagated = await client.get("/health", headers={"X-Request-ID": "trace-42"})
    assert propagated.headers["X-Request-ID"] == "trace-42"


async def test_readiness_healthy_and_degraded(test_settings: Settings) -> None:
    app = create_app(settings=test_settings)

    async def healthy_probe() -> ReadinessCheck:
        return ReadinessCheck(name="postgres", healthy=True, detail="connected")

    async def failing_probe() -> ReadinessCheck:
        return ReadinessCheck(name="postgres", healthy=False, detail="connection refused")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as ac,
    ):
        app.state.readiness_probes = [healthy_probe]
        ok_resp = await ac.get("/ready")
        assert ok_resp.status_code == 200
        assert ok_resp.json()["status"] == "ready"

        app.state.readiness_probes = [failing_probe]
        fail_resp = await ac.get("/ready")
        assert fail_resp.status_code == 503
        assert fail_resp.json()["status"] == "not_ready"
        assert fail_resp.json()["checks"][0]["healthy"] is False


async def test_centralized_exception_handlers(test_settings: Settings) -> None:
    non_debug_settings = test_settings.model_copy(update={"debug": False})
    app = create_app(settings=non_debug_settings)

    class _Payload(BaseModel):
        count: int

    @app.get("/_test/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Item missing", details={"item_id": "123"})

    @app.post("/_test/validate")
    async def validate_payload(payload: _Payload) -> dict[str, int]:
        return {"count": payload.count}

    @app.get("/_test/boom")
    async def raise_unexpected() -> None:
        raise RuntimeError("boom")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
        ) as ac,
    ):
        not_found = await ac.get("/_test/not-found", headers={"X-Request-ID": "req-404"})
        assert not_found.status_code == 404
        assert not_found.json()["error"] == {
            "code": "not_found",
            "message": "Item missing",
            "details": {"item_id": "123"},
            "request_id": "req-404",
        }

        invalid = await ac.post("/_test/validate", json={"count": "not-an-int"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "request_validation_error"

        boom = await ac.get("/_test/boom")
        assert boom.status_code == 500
        assert boom.json()["error"]["code"] == "internal_server_error"
        assert "boom" not in boom.json()["error"]["message"]
