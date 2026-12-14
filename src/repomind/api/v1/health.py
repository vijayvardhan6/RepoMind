"""Liveness and readiness probe endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from repomind.api.deps import get_health_service
from repomind.schemas.common import HealthResponse, ReadinessResponse
from repomind.services.health_service import HealthService

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service liveness probe",
)
async def health(
    health_service: Annotated[HealthService, Depends(get_health_service)],
) -> HealthResponse:
    """Return service liveness status."""
    return health_service.get_liveness()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Service readiness probe",
    responses={503: {"model": ReadinessResponse}},
)
async def ready(
    health_service: Annotated[HealthService, Depends(get_health_service)],
) -> ReadinessResponse | JSONResponse:
    """Return readiness status across registered dependency checks."""
    result = await health_service.check_readiness()
    if result.status != "ready":
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=result.model_dump(mode="json"),
        )
    return result
