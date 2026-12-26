"""Shared helpers for the --trust switch tests: real git repositories and worktrees in a temporary folder."""

from __future__ import annotations

import json
from pathlib import Path

from git_test_support import git


def make_repo(folder: Path) -> Path:
    """Create a git repository with one commit and return its resolved main checkout."""
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "commit", "-q", "--allow-empty", "-m", "start")
    return folder.resolve()


def add_worktree(repo: Path, folder: Path, branch: str) -> Path:
    """Create a linked worktree of repo at folder and return its resolved path."""
    git(repo, "worktree", "add", "-q", "-b", branch, str(folder))
    return folder.resolve()


def claude_record(home: Path, trusted: list[Path], **extra: object) -> Path:
    """Write ~/.claude.json under home with the folders accepted, indented as Claude writes it."""
    projects = {str(folder): {"hasTrustDialogAccepted": True, "allowedTools": []} for folder in trusted}
    path = home / ".claude.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"numStartups": 7, **extra, "projects": projects}, indent=2) + "\n", encoding="utf-8")
    return path


def codex_record(home: Path, text: str) -> Path:
    """Write ~/.codex/config.toml under home."""
    path = home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def workspaces_record(home: Path, listed: list[Path]) -> Path:
    """Write the Antigravity settings file under home with these trusted workspaces."""
    path = home / ".gemini" / "antigravity-cli" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"theme": "dark", "trustedWorkspaces": [str(item) for item in listed]}, indent=2),
                    encoding="utf-8")
    return path
