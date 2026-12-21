"""RepoMind MCP server exposing repository-scoped engineering memory tools."""

from __future__ import annotations

import argparse
from typing import Any, Literal

from mcp.server.fastmcp import Context, FastMCP

from repomind.core.config import Settings
from repomind.core.exceptions import DomainValidationError
from repomind.db.session import session_scope
from repomind.mcp.runtime import (
    MCPRuntime,
    build_lifespan,
    create_services,
    enforce_repository_scope,
    parse_memory_uuid,
    require_session_factory,
    translate_mcp_error,
)
from repomind.schemas.enums import FeedbackType, MemoryStatus, MemoryType
from repomind.schemas.memory import MemoryFeedbackCreate, MemoryFeedbackResponse, MemoryResponse
from repomind.schemas.search import SemanticSearchRequest, SemanticSearchResponse
from repomind.services.embedding_service import build_embedding_text

_SERVER_INSTRUCTIONS = (
    "RepoMind provides repository-scoped engineering memories (architectural decisions, "
    "constraints, incidents, patterns, pitfalls, dependencies, and operational knowledge). "
    "Always pass the target repository_id for the active workspace, inspect provenance "
    "(source_references) before relying on a memory, and report stale or inaccurate memories "
    "using report_memory_feedback."
)


def create_mcp_server(settings: Settings | None = None) -> FastMCP[MCPRuntime]:
    """Create and configure the RepoMind FastMCP server instance."""
    mcp = FastMCP[MCPRuntime](
        name="RepoMind",
        instructions=_SERVER_INSTRUCTIONS,
        lifespan=build_lifespan(settings),
    )

    @mcp.tool(
        name="search_memories",
        description=(
            "Search repository engineering memories using hybrid semantic + full-text search "
            "with historical intent, provenance, and related-memory discovery. "
            "Enforces repository_id isolation and optional service, module, memory_type, and "
            "lifecycle status filters. Returns matching memories, related_memories, similarity "
            "scores, and source_references."
        ),
    )
    async def search_memories(
        ctx: Context[Any, MCPRuntime, Any],
        query: str,
        repository_id: str,
        service_name: str | None = None,
        module_name: str | None = None,
        memory_type: MemoryType | list[MemoryType] | None = None,
        status: MemoryStatus | list[MemoryStatus] | None = None,
        top_k: int = 10,
    ) -> dict[str, Any]:
        """Search engineering memories in a repository by natural-language query."""
        try:
            runtime = ctx.request_context.lifespan_context
            repo_id = enforce_repository_scope(runtime, repository_id)
            search_request = SemanticSearchRequest(
                query=query,
                repository_id=repo_id,
                service_name=service_name,
                module_name=module_name,
                memory_type=memory_type,
                status=status,
                top_k=top_k,
            )
            session_factory = require_session_factory(runtime)
            async with session_scope(session_factory) as session:
                _, search_service = create_services(session, runtime)
                response = await search_service.search(search_request)
            return response.model_dump(mode="json")
        except Exception as exc:
            raise translate_mcp_error(exc) from exc

    @mcp.tool(
        name="get_memory",
        description=(
            "Retrieve complete details of a specific engineering memory by UUID within its "
            "repository scope, including lifecycle metadata and source_references provenance."
        ),
    )
    async def get_memory(
        ctx: Context[Any, MCPRuntime, Any],
        memory_id: str,
        repository_id: str,
    ) -> dict[str, Any]:
        """Retrieve a single memory record by ID within repository_id."""
        try:
            runtime = ctx.request_context.lifespan_context
            repo_id = enforce_repository_scope(runtime, repository_id)
            parsed_id = parse_memory_uuid(memory_id)
            session_factory = require_session_factory(runtime)
            async with session_scope(session_factory) as session:
                memory_service, _ = create_services(session, runtime)
                memory = await memory_service.get_memory(repo_id, parsed_id)
            return MemoryResponse.model_validate(memory).model_dump(mode="json")
        except Exception as exc:
            raise translate_mcp_error(exc) from exc

    @mcp.tool(
        name="get_related_memories",
        description=(
            "Retrieve other engineering memories semantically related to a given memory within "
            "the same repository, excluding the original memory and respecting lifecycle filters."
        ),
    )
    async def get_related_memories(
        ctx: Context[Any, MCPRuntime, Any],
        memory_id: str,
        repository_id: str,
        top_k: int = 5,
    ) -> dict[str, Any]:
        """Find semantically related memories in the same repository."""
        try:
            runtime = ctx.request_context.lifespan_context
            repo_id = enforce_repository_scope(runtime, repository_id)
            parsed_id = parse_memory_uuid(memory_id)
            if top_k < 1 or top_k > 100:
                raise DomainValidationError("top_k must be between 1 and 100.")

            session_factory = require_session_factory(runtime)
            async with session_scope(session_factory) as session:
                memory_service, search_service = create_services(session, runtime)
                source_memory = await memory_service.get_memory(repo_id, parsed_id)
                ref_labels = [
                    " ".join(
                        p
                        for p in (ref.ref_type, ref.external_id, ref.description)
                        if p
                    )
                    for ref in source_memory.source_references
                ]
                query_text = build_embedding_text(
                    title=source_memory.title,
                    memory_type=source_memory.memory_type,
                    content=source_memory.content,
                    tags=source_memory.tags,
                    source_references=ref_labels,
                )
                search_request = SemanticSearchRequest(
                    query=query_text,
                    repository_id=repo_id,
                    top_k=min(top_k + 1, 100),
                )
                search_response = await search_service.search(search_request)

            seen_ids = {source_memory.id}
            related: list[Any] = []
            for item in [*search_response.results, *search_response.related_memories]:
                if item.memory.id not in seen_ids:
                    seen_ids.add(item.memory.id)
                    related.append(item)
                if len(related) >= top_k:
                    break
            return SemanticSearchResponse(
                query=source_memory.title,
                repository_id=repo_id,
                total=len(related),
                results=related,
            ).model_dump(mode="json")
        except Exception as exc:
            raise translate_mcp_error(exc) from exc

    @mcp.tool(
        name="report_memory_feedback",
        description=(
            "Report a quality issue (stale, irrelevant, incorrect, or conflicting) for a "
            "repository memory without modifying or deleting the memory."
        ),
    )
    async def report_memory_feedback(
        ctx: Context[Any, MCPRuntime, Any],
        memory_id: str,
        repository_id: str,
        feedback_type: FeedbackType,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Record quality feedback for an existing memory."""
        try:
            runtime = ctx.request_context.lifespan_context
            repo_id = enforce_repository_scope(runtime, repository_id)
            parsed_id = parse_memory_uuid(memory_id)
            payload = MemoryFeedbackCreate(
                feedback_type=feedback_type,
                description=description,
            )
            session_factory = require_session_factory(runtime)
            async with session_scope(session_factory) as session:
                memory_service, _ = create_services(session, runtime)
                feedback = await memory_service.report_feedback(repo_id, parsed_id, payload)
            return MemoryFeedbackResponse.model_validate(feedback).model_dump(mode="json")
        except Exception as exc:
            raise translate_mcp_error(exc) from exc

    return mcp


def main() -> None:
    """CLI entrypoint for running the RepoMind MCP server."""
    parser = argparse.ArgumentParser(description="Run the RepoMind MCP server.")
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
        help="MCP transport protocol to use (default: stdio).",
    )
    args = parser.parse_args()
    transport: Literal["stdio", "sse", "streamable-http"] = args.transport
    create_mcp_server().run(transport=transport)


if __name__ == "__main__":
    main()
