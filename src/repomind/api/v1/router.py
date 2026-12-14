"""API v1 router aggregation."""

from fastapi import APIRouter

from repomind.api.v1.memories import router as memories_router
from repomind.api.v1.search import router as search_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(memories_router)
api_v1_router.include_router(search_router)
