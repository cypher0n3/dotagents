"""Shared helpers for the private-fork template tests: throwaway repositories and git calls."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import scratch_env
from git_test_support import clean_git_env

scratch_env.isolate()

REPO = Path(__file__).resolve().parent.parent
TEMPLATES = REPO / "templates" / "private-fork"
HOOK = TEMPLATES / "hooks" / "pre-push"
GUARD = TEMPLATES / "guard-public-push.sh"
SYNC = REPO / "scripts" / "private_fork_sync.sh"
SCHEDULE = TEMPLATES / "schedule"
SETUP = REPO / "scripts" / "private_fork_setup.sh"
PUBLIC_URL = "https://public.example/owner/dotagents.git"
PRIVATE_URL = "git@private.example:owner/dotagents-private.git"
ZERO = "0" * 40


def git_env() -> dict[str, str]:
    """Return an environment for git with no user configuration and a fixed identity."""
    return {
        **clean_git_env(),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }


def git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    """Run git in cwd and return its stripped output."""
    result = subprocess.run(["git", *args], cwd=cwd, env=env or git_env(), check=True,
                            capture_output=True, text=True)
    return result.stdout.strip()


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
