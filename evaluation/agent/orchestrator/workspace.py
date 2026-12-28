"""Isolated git worktree management and patch capture/application utilities."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


class WorkspaceError(RuntimeError):
    """Raised when git workspace creation, patch capture, or patch application fails."""


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    check: bool = True,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        input=input_bytes,
        capture_output=True,
        check=False,
    )
    if check and proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise WorkspaceError(f"git {' '.join(args)} failed ({proc.returncode}): {stderr}")
    return proc


def resolve_commit_sha(repo_path: Path, ref: str) -> str:
    """Resolve a git ref/branch/tag/SHA to its full immutable commit SHA."""
    if not repo_path.is_dir():
        raise WorkspaceError(f"Repository path does not exist: {repo_path}")
    proc = _run_git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=repo_path)
    return proc.stdout.decode("utf-8", errors="replace").strip()


@dataclass
class IsolatedWorkspace:
    """A detached git worktree pinned to an immutable commit SHA."""

    source_repo: Path
    worktree_path: Path
    commit_sha: str

    def capture_patch(self) -> tuple[str, list[str], int, int]:
        """Capture modified and untracked changes as a unified git diff.

        Returns ``(patch_text, changed_files, added_lines, deleted_lines)``.
        """
        # Stage all changes inside this isolated worktree so new untracked files
        # are included in the unified diff without touching the source repo history.
        _run_git(["add", "-A"], cwd=self.worktree_path)
        diff_proc = _run_git(
            ["diff", "--cached", "--binary", self.commit_sha],
            cwd=self.worktree_path,
        )
        patch_text = diff_proc.stdout.decode("utf-8", errors="replace")

        names_proc = _run_git(
            ["diff", "--cached", "--name-only", self.commit_sha],
            cwd=self.worktree_path,
        )
        changed_files = [
            line.strip().replace("\\", "/")
            for line in names_proc.stdout.decode("utf-8", errors="replace").splitlines()
            if line.strip()
        ]

        added_lines, deleted_lines = parse_diff_line_counts(patch_text)
        return patch_text, changed_files, added_lines, deleted_lines

    def apply_patch(self, patch_text: str) -> tuple[bool, str | None]:
        """Apply a unified diff patch cleanly to this workspace."""
        if not patch_text.strip():
            return True, None
        proc = _run_git(
            ["apply", "--whitespace=nowarn", "-"],
            cwd=self.worktree_path,
            check=False,
            input_bytes=patch_text.encode("utf-8"),
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            return False, err or f"git apply exited with code {proc.returncode}"
        return True, None

    def cleanup(self) -> None:
        """Remove the detached worktree and prune stale git metadata."""
        if self.worktree_path.exists():
            _run_git(
                ["worktree", "remove", "--force", str(self.worktree_path)],
                cwd=self.source_repo,
                check=False,
            )
            if self.worktree_path.exists():
                shutil.rmtree(self.worktree_path, ignore_errors=True)
        _run_git(["worktree", "prune"], cwd=self.source_repo, check=False)


def parse_diff_line_counts(patch_text: str) -> tuple[int, int]:
    """Count added and deleted lines in a unified git diff (excluding headers)."""
    added = 0
    deleted = 0
    for line in patch_text.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            deleted += 1
    return added, deleted


def extract_added_lines(patch_text: str) -> dict[str, list[str]]:
    """Map changed relative file paths to their added lines from a unified git diff."""
    by_file: dict[str, list[str]] = {}
    current_file: str | None = None
    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip().replace("\\", "/")
            by_file.setdefault(current_file, [])
        elif line.startswith("+++ /dev/null"):
            current_file = None
        elif line.startswith("+") and not line.startswith("+++") and current_file is not None:
            by_file[current_file].append(line[1:])
    return by_file


@contextmanager
def create_isolated_workspace(
    source_repo: Path,
    commit_sha: str,
    *,
    prefix: str = "repomind_eval_",
) -> Iterator[IsolatedWorkspace]:
    """Context manager yielding a clean detached git worktree at ``commit_sha``."""
    resolved_sha = resolve_commit_sha(source_repo, commit_sha)
    temp_root = Path(tempfile.mkdtemp(prefix=prefix))
    worktree_path = temp_root / "repo"
    workspace = IsolatedWorkspace(
        source_repo=source_repo,
        worktree_path=worktree_path,
        commit_sha=resolved_sha,
    )
    try:
        _run_git(
            ["worktree", "add", "--detach", str(worktree_path), resolved_sha],
            cwd=source_repo,
        )
        yield workspace
    finally:
        workspace.cleanup()
        shutil.rmtree(temp_root, ignore_errors=True)
