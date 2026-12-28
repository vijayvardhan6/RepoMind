"""Workspace file, search, edit, and command tools shared identically across both arms."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_IGNORED_DIRS = frozenset(
    {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}
)


@dataclass(frozen=True)
class ToolSpec:
    """Provider-agnostic tool definition with JSON Schema parameters."""

    name: str
    description: str
    parameters: dict[str, Any]


WORKSPACE_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="list_files",
        description="List files inside the repository workspace under an optional subdirectory.",
        parameters={
            "type": "object",
            "properties": {
                "subdir": {
                    "type": "string",
                    "description": "Relative directory path within the workspace (default '.').",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of file paths to return (default 200).",
                },
            },
        },
    ),
    ToolSpec(
        name="read_file",
        description="Read text lines from a file inside the repository workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path to the file."},
                "start_line": {"type": "integer", "description": "1-indexed start line."},
                "end_line": {"type": "integer", "description": "1-indexed inclusive end line."},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="search_text",
        description="Search for a regex or literal string across text files in the workspace.",
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regex pattern to search for."},
                "subdir": {"type": "string", "description": "Relative subdirectory (default '.')."},
                "max_results": {
                    "type": "integer",
                    "description": "Maximum matching lines (default 50).",
                },
            },
            "required": ["pattern"],
        },
    ),
    ToolSpec(
        name="write_file",
        description="Create or overwrite a text file inside the repository workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path to the file."},
                "content": {"type": "string", "description": "Full file content to write."},
            },
            "required": ["path", "content"],
        },
    ),
    ToolSpec(
        name="edit_file",
        description="Replace an exact target snippet in an existing file with replacement text.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path to the file."},
                "target": {"type": "string", "description": "Exact existing text to replace."},
                "replacement": {"type": "string", "description": "Replacement text."},
            },
            "required": ["path", "target", "replacement"],
        },
    ),
    ToolSpec(
        name="run_command",
        description="Run a shell command inside the repository workspace root.",
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Command line to execute."},
            },
            "required": ["command"],
        },
    ),
]


def _truncate(text: str, max_chars: int = 12000) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n... [truncated {len(text) - max_chars} chars]"


class WorkspaceToolExecutor:
    """Executes workspace tools strictly confined to an isolated worktree directory."""

    def __init__(self, workspace_path: Path, *, command_timeout_seconds: float = 60.0) -> None:
        self.root = workspace_path.resolve()
        self.command_timeout_seconds = command_timeout_seconds

    def _resolve_safe(self, rel_path: str) -> Path:
        candidate = (self.root / rel_path).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path escapes workspace root: {rel_path}") from exc
        return candidate

    def execute(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Execute a named workspace tool and return ``(output_text, is_error)``."""
        try:
            if name == "list_files":
                return self._list_files(**arguments), False
            if name == "read_file":
                return self._read_file(**arguments), False
            if name == "search_text":
                return self._search_text(**arguments), False
            if name == "write_file":
                return self._write_file(**arguments), False
            if name == "edit_file":
                return self._edit_file(**arguments), False
            if name == "run_command":
                return self._run_command(**arguments)
            return f"Unknown workspace tool: {name}", True
        except Exception as exc:
            return f"Error in {name}: {exc}", True

    def _list_files(self, subdir: str = ".", max_results: int = 200) -> str:
        base = self._resolve_safe(subdir)
        if not base.is_dir():
            raise FileNotFoundError(f"Directory not found: {subdir}")
        limit = max(1, min(int(max_results), 1000))
        files: list[str] = []
        for path in sorted(base.rglob("*")):
            if any(part in _IGNORED_DIRS for part in path.parts):
                continue
            if path.is_file():
                files.append(path.relative_to(self.root).as_posix())
                if len(files) >= limit:
                    break
        return json.dumps({"files": files, "count": len(files)})

    def _read_file(self, path: str, start_line: int = 1, end_line: int = 400) -> str:
        target = self._resolve_safe(path)
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(start_line))
        end = min(len(lines), max(start, int(end_line)))
        numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
        return _truncate("\n".join(numbered))

    def _search_text(self, pattern: str, subdir: str = ".", max_results: int = 50) -> str:
        base = self._resolve_safe(subdir)
        if not base.is_dir():
            raise FileNotFoundError(f"Directory not found: {subdir}")
        regex = re.compile(pattern)
        limit = max(1, min(int(max_results), 200))
        matches: list[dict[str, Any]] = []
        for path in sorted(base.rglob("*")):
            if any(part in _IGNORED_DIRS for part in path.parts) or not path.is_file():
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            rel = path.relative_to(self.root).as_posix()
            for lineno, line in enumerate(content.splitlines(), start=1):
                if regex.search(line):
                    matches.append({"file": rel, "line": lineno, "text": line[:300]})
                    if len(matches) >= limit:
                        return json.dumps({"matches": matches, "truncated": True})
        return json.dumps({"matches": matches, "truncated": False})

    def _write_file(self, path: str, content: str) -> str:
        target = self._resolve_safe(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} characters to {path}"

    def _edit_file(self, path: str, target: str, replacement: str) -> str:
        file_path = self._resolve_safe(path)
        if not file_path.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        original = file_path.read_text(encoding="utf-8")
        occurrences = original.count(target)
        if occurrences == 0:
            raise ValueError(f"Target snippet not found in {path}")
        if occurrences > 1:
            raise ValueError(
                f"Target snippet matched {occurrences} times in {path}; provide more context."
            )
        file_path.write_text(original.replace(target, replacement, 1), encoding="utf-8")
        return f"Updated {path}"

    def _run_command(self, command: str) -> tuple[str, bool]:
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(self.root),
                capture_output=True,
                text=True,
                timeout=self.command_timeout_seconds,
                check=False,
            )
            output = f"exit_code={proc.returncode}\n"
            if proc.stdout:
                output += f"STDOUT:\n{proc.stdout}\n"
            if proc.stderr:
                output += f"STDERR:\n{proc.stderr}\n"
            return _truncate(output), proc.returncode != 0
        except subprocess.TimeoutExpired:
            return f"Command timed out after {self.command_timeout_seconds}s", True
