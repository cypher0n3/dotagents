#!/usr/bin/env python3
"""Template for a meta repository's check script; copy it into the meta repo and fill in CHECKS and COMMANDS.

It runs every check on the meta checkout, on each child's main checkout, and on each child's worktrees
in the folder the layout allows, so a worktree is checked like the main checkout.
It keeps going after a failure and ends with the summary line of the check_report library.
See skills/agent-fleet/references/check-report-usage.md.
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

LAYOUT = "child-worktrees-in-meta"  # or "siblings"; keep in step with meta.worktree_layout in fleet-config.yaml
sys.path.insert(0, str(Path(os.environ.get("DOTAGENTS_SKILLS_LIB", "~/.agents/skills/_lib")).expanduser()))
check_report = importlib.import_module("check_report")


def git(cwd: Path, *args: str) -> str:
    """Run git in cwd and return its output, or an empty string when it fails."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    return "" if done.returncode else done.stdout


def files(root: Path) -> Iterator[Path]:
    """Yield the files of root, skipping .git, worktree folders, and any nested checkout or worktree."""
    for folder, names, found in os.walk(root):
        names[:] = [name for name in names if name != ".git" and not name.endswith("_worktrees")
                    and not (Path(folder, name, ".git")).exists()]
        for found_name in found:
            yield Path(folder, found_name)


def no_conflict_markers(root: Path) -> list[str]:
    """An example check: report each file of root that holds a merge conflict marker."""
    errors = []
    for path in files(root):
        try:
            if "\n<<<<<<< " in "\n" + path.read_text(encoding="utf-8", errors="ignore"):
                errors.append(f"{path.relative_to(root)}: merge conflict marker")
        except OSError as exc:
            errors.append(f"{path}: cannot read: {exc}")
    return errors


# Python checks: name and a function that takes a root folder and returns its error messages.
# COMMANDS: name and a command line, run with each root as its working directory.
CHECKS: list[tuple[str, Callable[[Path], list[str]]]] = [("conflict-markers", no_conflict_markers)]
COMMANDS: list[tuple[str, str]] = []  # for example ("lint", "just lint")


def children(meta: Path) -> list[Path]:
    """The child checkouts, read from the meta repository's .gitmodules."""
    lines = git(meta, "config", "-f", ".gitmodules", "--get-regexp", r"\.path$").splitlines()
    return [meta / line.split(" ", 1)[1] for line in lines]


def worktrees(meta: Path, child: Path) -> list[Path]:
    """The child's worktrees in the folder the layout allows; anything else is the hygiene check's to flag."""
    allowed = meta / f"{child.name}_worktrees" if LAYOUT == "child-worktrees-in-meta" else meta.parent
    prefix = "" if LAYOUT == "child-worktrees-in-meta" else f"{child.name}_wt-"
    found = [Path(line.split(" ", 1)[1]) for line in git(child, "worktree", "list", "--porcelain").splitlines()
             if line.startswith("worktree ")]
    return [path for path in found if path.parent == allowed and path.name.startswith(prefix)]


def label(root: Path, meta: Path) -> str:
    """Name a root for the report: its path and its branch."""
    branch = git(root, "branch", "--show-current").strip() or "detached"
    return f"{os.path.relpath(root, meta)} ({branch})"


def check_root(collector: "check_report.Collector", root: Path, meta: Path) -> None:
    """Run every check and command on one root and record each failure under the root's label."""
    where = label(root, meta)
    for name, function in CHECKS:
        for message in check_report.run_check(collector, f"{name} {where}", function, root):
            collector.error(message, check=f"{name} {where}")
    for name, command in COMMANDS:
        check_report.run_command(collector, f"{name} {where}", command, cwd=str(root))


def main(meta: Path) -> int:
    """Check the meta checkout, then each child's main checkout and worktrees; return the exit status."""
    collector = check_report.Collector()
    roots = [meta]
    for child in children(meta):
        roots += [child, *worktrees(meta, child)]
    for root in roots:
        check_root(collector, root, meta)
    return collector.finish()


if __name__ == "__main__":
    sys.exit(main(Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip() or ".")))
