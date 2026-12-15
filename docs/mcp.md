# RepoMind MCP Server Integration Guide

RepoMind includes a Model Context Protocol (MCP) server built with the official Python MCP SDK (`mcp`). It exposes RepoMind's memory capabilities as MCP tools so AI coding assistants (such as GitHub Copilot in VS Code, Claude Code, and Cursor) can retrieve repository-scoped engineering memories and report quality feedback.

## Available MCP Tools

| Tool | Purpose |
| --- | --- |
| `search_memories` | Natural-language semantic search over repository memories with `service_name`, `module_name`, `memory_type`, `status`, and `top_k` filters. Returns similarity scores and `source_references`. |
| `get_memory` | Retrieve full details of a memory by `memory_id` (UUID) and `repository_id`, including lifecycle metadata and `source_references`. |
| `get_related_memories` | Retrieve semantically related memories in the same repository for a given `memory_id`, excluding the source memory. |
| `report_memory_feedback` | Record quality feedback (`stale`, `irrelevant`, `incorrect`, `conflicting`) for a memory without modifying or deleting it. |

## Prerequisites & Installation

1. Ensure PostgreSQL with `pgvector` is running and migrations are applied (`alembic upgrade head`, or start the FastAPI server once with `REPOMIND_AUTO_MIGRATE=true`).
2. Install RepoMind with dependencies (includes `mcp`):

```bash
pip install -e .
```

Or with `uv`:

```bash
uv pip install -e ".[dev]"
```

## Environment Variables

The MCP server reads the same `REPOMIND_*` environment variables (and `.env` file) as the FastAPI service:

| Variable | Required | Description |
| --- | --- | --- |
| `REPOMIND_DATABASE_URL` | Yes | Async PostgreSQL connection string (e.g. `postgresql+asyncpg://postgres:postgres@localhost:5432/repomind`). |
| `REPOMIND_GOOGLE_API_KEY` | Yes | Google GenAI API key for embedding queries (`gemini-embedding-001`). |
| `REPOMIND_EMBEDDING_PROVIDER` | No | Embedding provider (default: `google`). |
| `REPOMIND_EMBEDDING_MODEL` | No | Embedding model (default: `gemini-embedding-001`). |
| `REPOMIND_MCP_REPOSITORY_ID` | No | Optional repository ID to pin the MCP server to a single workspace repository (rejects queries for any other `repository_id`). |
| `REPOMIND_LOG_LEVEL` | No | Logging level (`INFO` default; logs go to `stderr` so `stdio` JSON-RPC is never polluted). |

## Starting the MCP Server Manually

Run over `stdio` (default, used by coding assistants):

```bash
python -m repomind.mcp
```

Or using the installed console script:

```bash
repomind-mcp
```

Optional HTTP/SSE transports:

```bash
python -m repomind.mcp --transport streamable-http
```

## GitHub Copilot (VS Code) Configuration

Create `.vscode/mcp.json` in your target repository:

```json
{
  "servers": {
    "repomind": {
      "type": "stdio",
      "command": "C:\\Vijay_Projects\\RepoMind\\.venv\\Scripts\\python.exe",
      "args": ["-m", "repomind.mcp"],
      "env": {
        "REPOMIND_DATABASE_URL": "postgresql+asyncpg://postgres:postgres@localhost:5432/repomind",
        "REPOMIND_GOOGLE_API_KEY": "${env:REPOMIND_GOOGLE_API_KEY}",
        "REPOMIND_MCP_REPOSITORY_ID": "payment-service"
      }
    }
  }
}
```

> On macOS/Linux, point `command` to `/path/to/RepoMind/.venv/bin/python`.

## Claude Code Configuration

Add RepoMind as a project or user MCP server with the Claude Code CLI:

```bash
claude mcp add repomind \
  -e REPOMIND_DATABASE_URL="postgresql+asyncpg://postgres:postgres@localhost:5432/repomind" \
  -e REPOMIND_GOOGLE_API_KEY="your-google-genai-api-key" \
  -e REPOMIND_MCP_REPOSITORY_ID="payment-service" \
  -- /path/to/RepoMind/.venv/bin/python -m repomind.mcp
```

Or add `.mcp.json` to your project root:

```json
{
  "mcpServers": {
    "repomind": {
      "command": "/path/to/RepoMind/.venv/bin/python",
      "args": ["-m", "repomind.mcp"],
      "env": {
        "REPOMIND_DATABASE_URL": "postgresql+asyncpg://postgres:postgres@localhost:5432/repomind",
        "REPOMIND_GOOGLE_API_KEY": "your-google-genai-api-key",
        "REPOMIND_MCP_REPOSITORY_ID": "payment-service"
      }
    }
  }
}
```

## Verifying Available Tools

You can verify that the MCP server registers all four tools locally:

```bash
python -c "import asyncio; from repomind.mcp import create_mcp_server; tools = asyncio.run(create_mcp_server().list_tools()); print([t.name for t in tools])"
```

Expected output:

```text
['search_memories', 'get_memory', 'get_related_memories', 'report_memory_feedback']
```

## Example Queries to Test Memory Retrieval

Once connected in Copilot or Claude Code, try asking:

1. **Search architectural constraints:**
   > "Use RepoMind `search_memories` for `repository_id: 'payment-service'` to check why we retain the legacy payment response format."
2. **Inspect provenance for a specific memory:**
   > "Call `get_memory` for memory `<uuid>` in `payment-service` and show its PR/commit `source_references`."
3. **Explore related decisions:**
   > "Call `get_related_memories` for memory `<uuid>` in `payment-service` to find related constraints or incidents."
4. **Report outdated memory:**
   > "Call `report_memory_feedback` on memory `<uuid>` in `payment-service` with `feedback_type: 'stale'` explaining that the v1 webhook endpoint was retired."
