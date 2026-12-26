"""The main checkout of the repository that holds an agent home (spec: docs/specs/fleet-config.md, The Trust Switch).

Git answers, never the path name. A home is only part of a repository when that repository's own worktree
list names the home's top-level folder, so a `.git` file that claims another repository's directory gains none
of its trust.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .errors import FleetError

GIT_SECONDS = 20


def main_checkout(io, home: Path) -> Path:
    """Return the main checkout of the repository that holds home, or refuse with the reason."""
    start = home
    while not start.is_dir() and start != start.parent:
        start = start.parent
    lines = _git(io, ["-C", str(start), "rev-parse", "--path-format=absolute", "--show-toplevel",
                      "--git-common-dir"]).splitlines()
    if len(lines) != 2:
        raise FleetError("git did not name the top-level folder and the common directory")
    top, common = Path(lines[0]).resolve(), Path(lines[1])
    entries, bare = _worktrees(_git(io, ["--git-dir", str(common), "worktree", "list", "--porcelain"]))
    if not entries or bare:
        raise FleetError("the repository has no main checkout")
    if top not in entries:
        raise FleetError(f"{top} is not a worktree that {entries[0]} lists")
    return entries[0]


def _worktrees(text: str) -> tuple[list[Path], bool]:
    """Return the worktree paths in listed order, and whether the first one is bare."""
    paths: list[Path] = []
    bare = False
    for line in text.splitlines():
        if line.startswith("worktree "):
            paths.append(Path(line.removeprefix("worktree ")).resolve())
        elif line == "bare" and len(paths) == 1:
            bare = True
    return paths, bare


def _git(io, argv: list[str]) -> str:
    """Run git with a clean environment and return its output, or refuse."""
    env = {key: value for key, value in io.env.items() if not key.startswith("GIT_")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    try:
        done = subprocess.run(["git", *argv], env=env, capture_output=True, text=True, check=False,
                              timeout=GIT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise FleetError(f"git could not run: {error}") from error
    if done.returncode:
        detail = (done.stderr or done.stdout).strip().splitlines()
        raise FleetError(detail[-1] if detail else f"git exited {done.returncode}")
    return done.stdout
