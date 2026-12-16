"""Per-repository branch and worktree counts read from git on every run (R-FLEET-028, R-FLEET-033)."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from .bounded import run_bounded
from .errors import FleetError

GitRunner = Callable[[list[str], Path], str]
# A git call that runs this long is killed, so a hung repository cannot hold a hygiene run or kickoff forever.
GIT_TIMEOUT_SECONDS = 60.0


def git_runner(argv: list[str], repo: Path) -> str:
    """Run `git -C <repo> <argv>` without a shell and return its stdout; a hang past the timeout is an error."""
    git = shutil.which("git")
    if not git:
        raise FleetError("git not found in PATH")
    try:
        code, stdout, stderr = run_bounded([git, "-C", str(repo), *argv], None, GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise FleetError(f"git {argv[0]} timed out after {GIT_TIMEOUT_SECONDS:g} s in {repo}") from error
    except OSError as error:
        raise FleetError(f"cannot run git in {repo}: {error}") from error
    if code:
        raise FleetError(f"git {argv[0]} failed in {repo}: {stderr.strip()}")
    return stdout


def declared_repos(work_root: Path) -> list[Path]:
    """Return the repository checkouts declared as repos/<name>/, sorted by name."""
    repos = work_root / "repos"
    if not repos.is_dir():
        return []
    return sorted(path for path in repos.iterdir() if path.is_dir())


def primary_repos(work_root: Path) -> list[Path]:
    """Return the declared repositories, leaving out linked worktrees (a .git file), so each repository counts once."""
    return [repo for repo in declared_repos(work_root) if not (repo / ".git").is_file()]


def count_branches(git: GitRunner, repo: Path) -> int:
    """Count local branches with `git for-each-ref refs/heads`."""
    return len(git(["for-each-ref", "--format=%(refname)", "refs/heads"], repo).splitlines())


def count_worktrees(git: GitRunner, repo: Path) -> int:
    """Count worktrees, the main one included, with `git worktree list --porcelain`."""
    lines = git(["worktree", "list", "--porcelain"], repo).splitlines()
    return sum(1 for line in lines if line.startswith("worktree "))


def status_lines(git: GitRunner, repo: Path) -> list[str]:
    """Return `git status --porcelain` lines."""
    return git(["status", "--porcelain"], repo).splitlines()


def hygiene_entry(git: GitRunner, repo: Path, branch_cap: int, worktree_cap: int) -> dict:
    """Return one repository's counts against its caps, or the git error that stopped the count."""
    try:
        branches, worktrees = count_branches(git, repo), count_worktrees(git, repo)
    except FleetError as error:
        return {"name": repo.name, "error": str(error)}
    return {"name": repo.name, "branches": branches, "branch_cap": branch_cap, "worktrees": worktrees,
            "worktree_cap": worktree_cap, "over_cap": branches > branch_cap or worktrees > worktree_cap}


def hygiene_report(work_root: Path, git: GitRunner, branch_cap: int, worktree_cap: int) -> dict:
    """Return the repo-hygiene document for every declared repository."""
    return {"repos": [hygiene_entry(git, repo, branch_cap, worktree_cap) for repo in primary_repos(work_root)]}
