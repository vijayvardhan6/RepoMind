"""Health and readiness evaluation outside API route handlers."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from repomind.core.config import Settings
from repomind.schemas.common import HealthResponse, ReadinessCheck, ReadinessResponse

ReadinessProbe = Callable[[], Awaitable[ReadinessCheck]]


class HealthService:
    """Evaluates service liveness and dependency readiness."""

    def __init__(self, settings: Settings, probes: list[ReadinessProbe] | None = None) -> None:
        self._settings = settings
        self._probes = probes or []

    def get_liveness(self) -> HealthResponse:
        """Return basic service liveness metadata."""
        return HealthResponse(
            status="ok",
            service=self._settings.app_name,
            version=self._settings.app_version,
            env=self._settings.env,
            timestamp=datetime.now(UTC),
        )

    async def check_readiness(self) -> ReadinessResponse:
        """Run all registered readiness probes and aggregate results."""
        checks: list[ReadinessCheck] = []
        for probe in self._probes:
            try:
                checks.append(await probe())
            except Exception as exc:
                checks.append(
                    ReadinessCheck(
                        name=getattr(probe, "__name__", "unknown"),
                        healthy=False,
                        detail=str(exc),
                    )
                )

        all_healthy = all(check.healthy for check in checks)
        return ReadinessResponse(
            status="ready" if all_healthy else "not_ready",
            checks=checks,
        )
