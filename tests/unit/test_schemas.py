"""Unit tests for shared Pydantic request/response conventions."""

from repomind.schemas.common import BaseSchema, ErrorDetail, ErrorResponse, PaginatedResponse


class _SampleItem(BaseSchema):
    name: str


def test_base_schema_strips_whitespace() -> None:
    item = _SampleItem(name="  payments-service  ")
    assert item.name == "payments-service"


def test_error_response_serialization() -> None:
    resp = ErrorResponse(
        error=ErrorDetail(
            code="not_found",
            message="Memory not found",
            details={"id": "mem_1"},
            request_id="req-1",
        )
    )
    dumped = resp.model_dump()
    assert dumped["error"]["code"] == "not_found"
    assert dumped["error"]["request_id"] == "req-1"


def test_paginated_response() -> None:
    page = PaginatedResponse[_SampleItem](
        items=[_SampleItem(name="a")],
        total=1,
        limit=10,
        offset=0,
    )
    assert len(page.items) == 1
    assert page.total == 1
