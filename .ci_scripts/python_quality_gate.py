#!/usr/bin/env python3
"""Reject tracked Python files outside the roots that `just lint-python` checks.

A Python file anywhere else would silently skip every lint gate. The owned
roots are the justfile's python_roots plus .ci_scripts/extra_python_roots, the
same roots python_lint_roots.py hands to the lint and test recipes.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path, PurePosixPath

from python_lint_roots import owned_roots


def uncovered_python_paths(paths: list[str], roots: list[str]) -> list[str]:
    """Return the sorted paths that no root in roots contains."""
    uncovered = []
    for path in paths:
        normalized = PurePosixPath(path).as_posix()
        if not any(normalized.startswith(root + "/") for root in roots):
            uncovered.append(normalized)
    return sorted(uncovered)


def tracked_python_paths(repository_root: Path) -> list[str]:
    """Return the Python files Git tracks, ignoring untracked and ignored files."""
    result = subprocess.run(
        ["git", "ls-files", "--", "*.py"],
        cwd=repository_root,
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def main() -> int:
    """Return 0 when every tracked Python file sits under an owned root, else report the strays and return 1."""
    repository_root = Path(__file__).resolve().parent.parent
    try:
        roots = owned_roots(repository_root)
    except ValueError as error:
        print(f"Python quality gate cannot read its roots: {error}", file=sys.stderr)
        return 1
    try:
        tracked = tracked_python_paths(repository_root)
    except subprocess.CalledProcessError as error:
        print("Python quality gate cannot list tracked files: " + error.stderr.strip(), file=sys.stderr)
        return 1
    except OSError as error:
        print(f"Python quality gate cannot run git: {error}", file=sys.stderr)
        return 1
    uncovered = uncovered_python_paths(tracked, roots)
    if uncovered:
        print("Python quality gate does not own these tracked paths:", file=sys.stderr)
        for path in uncovered:
            print(f"  {path}", file=sys.stderr)
        print(
            "Move them under an owned root, or add their root to python_roots in the justfile"
            " or to .ci_scripts/extra_python_roots.",
            file=sys.stderr,
        )
        return 1
    print("Python quality roots: " + ", ".join(roots) + " (all tracked Python files covered)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
