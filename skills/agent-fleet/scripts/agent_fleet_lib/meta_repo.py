"""Git reads of a meta repository: its children from .gitmodules, their worktrees, and their target tips.

Spec: docs/specs/meta-repos.md (Inventory, Pin Tool).
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .bounded import Completed, run_bounded
from .errors import FleetError

GIT_TIMEOUT_SECONDS = 120.0
DEFAULT_BRANCH = "main"
SUBMODULE_KEYS = r"^submodule\..*\.(path|branch)$"
EXIT_REFUSED = 3

Run = Callable[[list[str]], Completed]


class MetaRefusal(FleetError):
    """The tool refused to act, or found problems; exit status 3."""

    exit_code = EXIT_REFUSED


def default_run(argv: list[str]) -> Completed:
    """Run one command with the time limit; a hang or a missing program is a FleetError."""
    program = shutil.which(argv[0])
    if not program:
        raise FleetError(f"{argv[0]} not found in PATH")
    try:
        return run_bounded([program, *argv[1:]], None, GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise FleetError(f"{' '.join(argv[:4])} timed out after {GIT_TIMEOUT_SECONDS:g} s") from error
    except OSError as error:
        raise FleetError(f"cannot run {argv[0]}: {error}") from error


class Git:
    """git calls in one repository at a time, through an injected runner."""

    def __init__(self, run: Run = default_run) -> None:
        self._run = run

    def call(self, repo: Path, *args: str) -> Completed:
        """Run `git -C repo args` and return its exit code and output."""
        return self._run(["git", "-C", str(repo), *args])

    def out(self, repo: Path, *args: str) -> str:
        """Return the output of a git call that must succeed."""
        code, stdout, stderr = self.call(repo, *args)
        if code:
            raise FleetError(f"git {' '.join(args[:2])} failed in {repo}: {stderr.strip() or stdout.strip()}")
        return stdout

    def ok(self, repo: Path, *args: str) -> bool:
        """Return whether a git call exits 0."""
        return not self.call(repo, *args)[0]


@dataclass(frozen=True)
class Child:
    """One child repository: a submodule of the meta repository."""

    name: str
    path: str
    branch: str
    checkout: Path

    @property
    def initialized(self) -> bool:
        """Return whether the submodule is checked out."""
        return (self.checkout / ".git").exists()

    def entry(self) -> dict:
        """Return the inventory YAML entry."""
        return {"name": self.name, "path": self.path, "initialized": self.initialized, "branch": self.branch}


def _submodule_values(git: Git, meta: Path) -> dict[str, dict[str, str]]:
    """Return each submodule's path and branch values from .gitmodules."""
    if not (meta / ".gitmodules").is_file():
        return {}
    code, stdout, stderr = git.call(meta, "config", "-f", ".gitmodules", "--get-regexp", SUBMODULE_KEYS)
    if code not in (0, 1):
        raise FleetError(f"cannot read {meta / '.gitmodules'}: {stderr.strip()}")
    values: dict[str, dict[str, str]] = {}
    for line in stdout.splitlines():
        key, _, value = line.partition(" ")
        name, _, field = key.removeprefix("submodule.").rpartition(".")
        values.setdefault(name, {})[field] = value.strip()
    return values


def inventory(git: Git, meta: Path) -> list[Child]:
    """Return the children of the meta checkout, read live from .gitmodules; two children of one name are an error."""
    children: dict[str, Child] = {}
    for submodule, values in _submodule_values(git, meta).items():
        path = values.get("path")
        if not path:
            raise FleetError(f"{meta / '.gitmodules'}: submodule {submodule} has no path")
        name = PurePosixPath(path).name
        if name in children:
            raise FleetError(f"{meta / '.gitmodules'}: children {children[name].path} and {path} share the name "
                             f"{name}")
        children[name] = Child(name, path, values.get("branch") or DEFAULT_BRANCH, meta / path)
    return sorted(children.values(), key=lambda child: child.name)


def require_initialized(child: Child) -> None:
    """Stop with a pointer to the sync recipe when the child is not checked out."""
    if not child.initialized:
        raise MetaRefusal(f"child {child.name} is not initialized at {child.checkout}; run `just sync` in the meta "
                          "checkout")


@dataclass(frozen=True)
class Worktree:
    """One entry of `git worktree list --porcelain`."""

    path: Path
    branch: str
    main: bool


def worktrees(git: Git, repo: Path) -> list[Worktree]:
    """Return the worktrees of repo; the first is the main one."""
    found: list[Worktree] = []
    path, branch = None, ""
    for line in [*git.out(repo, "worktree", "list", "--porcelain").splitlines(), ""]:
        if line.startswith("worktree "):
            path, branch = Path(line.removeprefix("worktree ")), "detached"
        elif line.startswith("branch "):
            branch = line.removeprefix("branch refs/heads/")
        elif not line and path is not None:
            found.append(Worktree(path, branch, not found))
            path = None
    return found


def branch_of(git: Git, root: Path) -> str:
    """Return the branch checked out at root, or `detached`."""
    code, stdout, _ = git.call(root, "branch", "--show-current")
    return stdout.strip() if not code and stdout.strip() else "detached"


def require_branch(git: Git, child: Child) -> None:
    """Refuse a target branch that could be read as an option or is not a valid branch name."""
    if child.branch.startswith("-") or not git.ok(child.checkout, "check-ref-format", "--branch", child.branch):
        raise MetaRefusal(f"child {child.name}: {child.branch!r} in .gitmodules is not a valid branch name")


def target_tip(git: Git, child: Child) -> str:
    """Return the ref of the child's target branch tip: origin/<branch> after a fetch, else the local branch."""
    require_branch(git, child)
    if git.ok(child.checkout, "remote", "get-url", "origin"):
        refspec = f"+refs/heads/{child.branch}:refs/remotes/origin/{child.branch}"
        git.out(child.checkout, "fetch", "--quiet", "origin", "--", refspec)
        return f"refs/remotes/origin/{child.branch}"
    return f"refs/heads/{child.branch}"


def reachable(git: Git, child: Child, commit: str, tip: str) -> bool:
    """Return whether commit is an ancestor of, or equal to, tip in the child."""
    return git.ok(child.checkout, "merge-base", "--is-ancestor", commit, tip)


def resolve(git: Git, repo: Path, ref: str) -> str:
    """Return the full commit id of ref in repo, or raise a refusal naming it."""
    code, stdout, _ = git.call(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if code:
        raise MetaRefusal(f"{ref} is not a commit in {repo}")
    return stdout.strip()
