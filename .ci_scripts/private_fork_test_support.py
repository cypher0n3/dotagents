"""Shared helpers for the private-fork template tests: throwaway repositories and git calls."""

from __future__ import annotations

import os
from pathlib import Path

import scratch_env
from git_test_support import git

scratch_env.isolate()

REPO = Path(__file__).resolve().parent.parent
TEMPLATES = REPO / "templates" / "private-fork"
GUARD = TEMPLATES / "guard-public-push.sh"
SYNC = REPO / "scripts" / "private_fork_sync.sh"
SCHEDULE = TEMPLATES / "schedule"
SETUP = REPO / "scripts" / "private_fork_setup.sh"
PUBLIC_URL = "https://public.example/owner/dotagents.git"
ZERO = "0" * 40


def commit(repo: Path, name: str, text: str | None = None) -> str:
    """Write a file in repo, commit it, and return the sha."""
    path = repo / name.replace(" ", "-")
    path.write_text(f"{name}\n" if text is None else text, encoding="utf-8")
    git(repo, "add", path.name)
    git(repo, "commit", "--quiet", "-m", f"change {name}")
    return git(repo, "rev-parse", "HEAD")


def path_with(directory: Path) -> str:
    """Return PATH with directory first."""
    return f"{directory}{os.pathsep}{os.environ['PATH']}"
