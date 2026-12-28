"""Async stdio MCP client wrapper for connecting to the live RepoMind MCP server."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from evaluation.agent.adapters.workspace_tools import ToolSpec
from evaluation.agent.orchestrator.config import MCPServerConfig


def _extract_memory_ids(payload: Any) -> list[str]:
    """Recursively extract returned RepoMind memory UUIDs for diagnostic telemetry."""
    found: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            mem = node.get("memory")
            if isinstance(mem, dict) and isinstance(mem.get("id"), str):
                found.append(mem["id"])
            elif isinstance(node.get("id"), str) and "memory_type" in node:
                found.append(node["id"])
            for value in node.values():
                if isinstance(value, (dict, list)):
                    _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(payload)
    # Preserve order while deduplicating.
    return list(dict.fromkeys(found))


class RepoMindMCPClient:
    """Thin wrapper over an active MCP ClientSession exposing RepoMind tools."""

    def __init__(self, session: ClientSession, tool_specs: list[ToolSpec]) -> None:
        self._session = session
        self.tool_specs = tool_specs
        self.tool_names = {spec.name for spec in tool_specs}

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> tuple[str, bool, list[str]]:
        """Invoke an MCP tool and return ``(output_text, is_error, memory_ids_returned)``."""
        result = await self._session.call_tool(name, arguments=arguments)
        is_error = bool(getattr(result, "isError", False))
        text_parts: list[str] = []
        memory_ids: list[str] = []

        for block in getattr(result, "content", []) or []:
            text = getattr(block, "text", None)
            if text is None:
                continue
            text_parts.append(text)
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                continue
            memory_ids.extend(_extract_memory_ids(parsed))

        combined = "\n".join(text_parts) if text_parts else ""
        return combined, is_error, list(dict.fromkeys(memory_ids))


@asynccontextmanager
async def connect_repomind_mcp(
    mcp_config: MCPServerConfig,
    *,
    repository_id: str,
) -> AsyncIterator[RepoMindMCPClient]:
    """Spawn the RepoMind MCP server over stdio and yield a connected client."""
    env = os.environ.copy()
    env.update(mcp_config.env)
    if mcp_config.pin_repository_id:
        env["REPOMIND_MCP_REPOSITORY_ID"] = repository_id

    server_params = StdioServerParameters(
        command=mcp_config.command,
        args=mcp_config.args,
        env=env,
    )
    async with (
        stdio_client(server_params) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        listed = await session.list_tools()
        specs: list[ToolSpec] = []
        for tool in listed.tools:
            schema = tool.inputSchema if isinstance(tool.inputSchema, dict) else {"type": "object"}
            specs.append(
                ToolSpec(
                    name=tool.name,
                    description=tool.description or "",
                    parameters=schema,
                )
            )
        yield RepoMindMCPClient(session=session, tool_specs=specs)
