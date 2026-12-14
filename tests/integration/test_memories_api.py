"""Integration tests for FastAPI v1 memory management endpoints and OpenAPI docs."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from repomind.api.deps import get_memory_repository
from repomind.core.config import Settings
from repomind.main import create_app
from repomind.models.memory import Memory, MemoryEmbedding, MemorySourceReference
from repomind.schemas.memory import MemoryListFilters


class _InMemoryApiRepository:
    """In-memory repository stub for API integration tests without a live DB."""

    def __init__(self) -> None:
        self.items: dict[uuid.UUID, Memory] = {}

    async def create(self, memory: Memory) -> Memory:
        if memory.id is None:
            memory.id = uuid.uuid4()
        now = datetime.now(UTC)
        memory.created_at = memory.created_at or now
        memory.updated_at = memory.updated_at or now
        for ref in memory.source_references:
            if ref.id is None:
                ref.id = uuid.uuid4()
            ref.memory_id = memory.id
            ref.created_at = ref.created_at or now
            ref.updated_at = ref.updated_at or now
        self.items[memory.id] = memory
        return memory

    async def get_by_id(self, repository_id: str, memory_id: uuid.UUID) -> Memory | None:
        memory = self.items.get(memory_id)
        if memory is None or memory.repository_id != repository_id:
            return None
        return memory

    async def list_memories(
        self,
        repository_id: str,
        filters: MemoryListFilters,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Memory], int]:
        results = [m for m in self.items.values() if m.repository_id == repository_id]
        if filters.statuses:
            allowed = {s.value for s in filters.statuses}
            results = [m for m in results if m.status in allowed]
        if filters.memory_types:
            allowed_types = {t.value for t in filters.memory_types}
            results = [m for m in results if m.memory_type in allowed_types]
        if filters.scope is not None:
            results = [m for m in results if m.scope == filters.scope.value]
        if filters.service_name is not None:
            results = [m for m in results if m.service_name == filters.service_name]
        if filters.module_name is not None:
            results = [m for m in results if m.module_name == filters.module_name]
        if filters.created_by is not None:
            results = [m for m in results if m.created_by == filters.created_by]
        if filters.min_confidence is not None:
            results = [m for m in results if m.confidence >= filters.min_confidence]
        if filters.tags:
            tag_set = set(filters.tags)
            results = [m for m in results if tag_set.intersection(m.tags)]
        if filters.scope_paths:
            path_set = set(filters.scope_paths)
            results = [m for m in results if path_set.intersection(m.scope_paths)]

        results.sort(key=lambda m: (m.created_at, m.id), reverse=True)
        total = len(results)
        return results[offset : offset + limit], total

    async def save(self, memory: Memory) -> Memory:
        self.items[memory.id] = memory
        return memory

    async def replace_source_references(
        self,
        memory: Memory,
        new_references: list[MemorySourceReference],
    ) -> None:
        now = datetime.now(UTC)
        for ref in new_references:
            if ref.id is None:
                ref.id = uuid.uuid4()
            ref.memory_id = memory.id
            ref.created_at = ref.created_at or now
            ref.updated_at = ref.updated_at or now
        memory.source_references = list(new_references)

    async def upsert_embedding(self, embedding_record: MemoryEmbedding) -> MemoryEmbedding:
        memory = self.items.get(embedding_record.memory_id)
        if memory is not None:
            memory.embeddings = [embedding_record]
        return embedding_record


@pytest.fixture
async def api_client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to FastAPI with an in-memory repository override."""
    app = create_app(settings=test_settings)
    fake_repo = _InMemoryApiRepository()
    app.dependency_overrides[get_memory_repository] = lambda: fake_repo

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
        ) as async_client,
    ):
        yield async_client


def _sample_payload(
    *,
    title: str = "Reuse idempotency keys",
    status: str = "active",
    with_provenance: bool = True,
) -> dict:
    payload: dict = {
        "title": title,
        "content": "Payment retries must reuse the original idempotency key.",
        "memory_type": "constraint",
        "scope": "repository",
        "status": status,
        "service_name": "checkout",
        "module_name": "retry",
        "scope_paths": ["src/checkout/retry/**"],
        "tags": ["payments", "resilience"],
        "confidence": 0.95,
        "extra_metadata": {"ticket": "PAY-42"},
        "created_by": "alice@acme.dev",
    }
    if with_provenance:
        payload["source_references"] = [
            {
                "ref_type": "pull_request",
                "external_id": "PR-412",
                "url": "https://github.com/acme/payments/pull/412",
            }
        ]
    return payload


async def test_memory_crud_and_provenance_preservation(api_client: AsyncClient) -> None:
    repo = "acme/payments"
    create_resp = await api_client.post(
        f"/api/v1/repositories/{repo}/memories",
        json=_sample_payload(),
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    memory_id = created["id"]
    assert created["repository_id"] == repo
    assert created["status"] == "active"
    assert len(created["source_references"]) == 1

    # Retrieve by ID
    get_resp = await api_client.get(f"/api/v1/repositories/{repo}/memories/{memory_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["title"] == "Reuse idempotency keys"

    # Cross-repository isolation returns 404
    other_resp = await api_client.get(f"/api/v1/repositories/acme/orders/memories/{memory_id}")
    assert other_resp.status_code == 404
    assert other_resp.json()["error"]["code"] == "memory_not_found"

    # Partial PATCH preserves provenance when source_references is omitted
    patch_resp = await api_client.patch(
        f"/api/v1/repositories/{repo}/memories/{memory_id}",
        json={
            "title": "Always reuse idempotency keys on retry",
            "tags": ["payments", "idempotency"],
            "updated_by": "bob@acme.dev",
        },
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["title"] == "Always reuse idempotency keys on retry"
    assert patched["tags"] == ["payments", "idempotency"]
    assert patched["updated_by"] == "bob@acme.dev"
    assert patched["created_at"] == created["created_at"]
    assert patched["updated_at"] >= created["updated_at"]
    assert len(patched["source_references"]) == 1
    assert patched["source_references"][0]["external_id"] == "PR-412"


async def test_list_memories_with_pagination_and_filters(api_client: AsyncClient) -> None:
    repo = "payments-service"
    for idx in range(3):
        resp = await api_client.post(
            f"/api/v1/repositories/{repo}/memories",
            json=_sample_payload(title=f"Memory {idx}", status="active"),
        )
        assert resp.status_code == 201

    pending_payload = _sample_payload(
        title="Pending memory",
        status="pending",
        with_provenance=False,
    )
    pending_payload["memory_type"] = "pitfall"
    pending_payload["service_name"] = "ledger"
    pending_payload["tags"] = ["ledger"]
    pending_payload["confidence"] = 0.5
    assert (
        await api_client.post(f"/api/v1/repositories/{repo}/memories", json=pending_payload)
    ).status_code == 201

    # Paginated list
    page1 = await api_client.get(
        f"/api/v1/repositories/{repo}/memories",
        params={"limit": 2, "offset": 0},
    )
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 4
    assert len(body1["items"]) == 2

    # Filtered list
    filtered = await api_client.get(
        f"/api/v1/repositories/{repo}/memories",
        params={
            "status": ["pending"],
            "memory_type": ["pitfall"],
            "service_name": "ledger",
            "tag": ["ledger"],
            "min_confidence": 0.4,
        },
    )
    assert filtered.status_code == 200
    filtered_body = filtered.json()
    assert filtered_body["total"] == 1
    assert filtered_body["items"][0]["title"] == "Pending memory"


async def test_lifecycle_transitions_archive_and_supersede(api_client: AsyncClient) -> None:
    repo = "acme/payments"

    # Create pending memory without provenance
    pending_resp = await api_client.post(
        f"/api/v1/repositories/{repo}/memories",
        json=_sample_payload(title="Draft note", status="pending", with_provenance=False),
    )
    assert pending_resp.status_code == 201
    pending_id = pending_resp.json()["id"]

    # Transition pending -> active without provenance fails with 422
    no_prov = await api_client.post(
        f"/api/v1/repositories/{repo}/memories/{pending_id}/transition",
        json={"target_status": "active", "updated_by": "bob@acme.dev"},
    )
    assert no_prov.status_code == 422
    assert no_prov.json()["error"]["code"] == "provenance_required"

    # Archive pending memory -> rejected
    del_pending = await api_client.delete(
        f"/api/v1/repositories/{repo}/memories/{pending_id}",
        params={"updated_by": "bob@acme.dev"},
    )
    assert del_pending.status_code == 200
    assert del_pending.json()["status"] == "rejected"

    # Archived/rejected memory cannot transition or be updated
    bad_trans = await api_client.post(
        f"/api/v1/repositories/{repo}/memories/{pending_id}/transition",
        json={"target_status": "active", "updated_by": "bob@acme.dev"},
    )
    assert bad_trans.status_code == 409
    assert bad_trans.json()["error"]["code"] == "invalid_lifecycle_transition"

    # Create active memory and supersede it
    active_resp = await api_client.post(
        f"/api/v1/repositories/{repo}/memories",
        json=_sample_payload(title="Old sync rule", status="active"),
    )
    assert active_resp.status_code == 201
    old_id = active_resp.json()["id"]

    # Direct transition to superseded is rejected
    direct_sup = await api_client.post(
        f"/api/v1/repositories/{repo}/memories/{old_id}/transition",
        json={"target_status": "superseded", "updated_by": "bob@acme.dev"},
    )
    assert direct_sup.status_code == 409

    # Supersede endpoint marks old superseded and creates active replacement
    sup_resp = await api_client.post(
        f"/api/v1/repositories/{repo}/memories/{old_id}/supersede",
        json={
            "title": "New async rule",
            "content": "Use async queue with idempotency key.",
            "source_references": [
                {"ref_type": "pull_request", "external_id": "PR-777"}
            ],
            "created_by": "bob@acme.dev",
        },
    )
    assert sup_resp.status_code == 201
    replacement = sup_resp.json()
    assert replacement["status"] == "active"
    assert replacement["supersedes_memory_id"] == old_id

    old_after = await api_client.get(f"/api/v1/repositories/{repo}/memories/{old_id}")
    assert old_after.status_code == 200
    assert old_after.json()["status"] == "superseded"

    # Archive replacement -> deprecated
    arch_resp = await api_client.delete(
        f"/api/v1/repositories/{repo}/memories/{replacement['id']}",
        params={"updated_by": "bob@acme.dev"},
    )
    assert arch_resp.status_code == 200
    assert arch_resp.json()["status"] == "deprecated"


async def test_invalid_inputs_and_missing_records(api_client: AsyncClient) -> None:
    missing_id = uuid.uuid4()
    not_found = await api_client.get(f"/api/v1/repositories/acme/payments/memories/{missing_id}")
    assert not_found.status_code == 404

    bad_repo = await api_client.post(
        "/api/v1/repositories/acme$payments/memories",
        json=_sample_payload(),
    )
    assert bad_repo.status_code == 422

    mismatch_payload = _sample_payload()
    mismatch_payload["repository_id"] = "acme/other"
    mismatch_resp = await api_client.post(
        "/api/v1/repositories/acme/payments/memories",
        json=mismatch_payload,
    )
    assert mismatch_resp.status_code == 422

    bad_payload = await api_client.post(
        "/api/v1/repositories/acme/payments/memories",
        json={"title": "", "content": "", "memory_type": "invalid", "created_by": "a"},
    )
    assert bad_payload.status_code == 422


async def test_openapi_documentation_includes_memory_endpoints(api_client: AsyncClient) -> None:
    openapi_resp = await api_client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    spec = openapi_resp.json()
    paths = spec["paths"]
    assert "/api/v1/repositories/{repository_id}/memories" in paths
    assert "/api/v1/repositories/{repository_id}/memories/{memory_id}" in paths
    assert "/api/v1/repositories/{repository_id}/memories/{memory_id}/transition" in paths
    assert "/api/v1/repositories/{repository_id}/memories/{memory_id}/supersede" in paths

    docs_resp = await api_client.get("/docs")
    assert docs_resp.status_code == 200
