#!/usr/bin/env python3
"""Reject tracked Python files outside the roots that `just lint-python` checks, and tracked scripts not executable.

A Python file anywhere else would silently skip every lint gate. The owned
roots are the justfile's python_roots plus .ci_scripts/extra_python_roots, the
same roots python_lint_roots.py hands to the lint and test recipes.

A tracked file that starts with `#!` is a script and must have Git mode 100755,
so it runs by its path on every clone.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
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


SCRIPT_START = b"#!"
PLAIN_MODE = "100644"


def scripts_without_exec_bit(entries: list[tuple[str, str]], start_of: Callable[[str], bytes]) -> list[str]:
    """Return the sorted paths of plain files, mode 100644, whose content starts_of reports as starting with #!."""
    return sorted(path for mode, path in entries if mode == PLAIN_MODE and start_of(path) == SCRIPT_START)


def tracked_modes(repository_root: Path) -> list[tuple[str, str]]:
    """Return the Git mode and path of every tracked file."""
    result = subprocess.run(["git", "ls-files", "--stage", "-z"], cwd=repository_root, check=True,
                            capture_output=True, text=True)
    entries = []
    for record in result.stdout.split("\0"):
        if record:
            meta, path = record.split("\t", 1)
            entries.append((meta.split(" ", 1)[0], path))
    return entries


def file_start(repository_root: Path, path: str) -> bytes:
    """Return the first two bytes of a tracked file, or nothing when it is missing from the work tree."""
    try:
        with (repository_root / path).open("rb") as handle:
            return handle.read(len(SCRIPT_START))
    except FileNotFoundError:
        return b""


def check_exec_bits(repository_root: Path) -> int:
    """Return 0 when every tracked script is executable, else name each one and the fix and return 1."""
    try:
        entries = tracked_modes(repository_root)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Executable-bit check cannot list tracked files: {error}", file=sys.stderr)
        return 1
    missing = scripts_without_exec_bit(entries, lambda path: file_start(repository_root, path))
    if not missing:
        print("Executable bits: every tracked file that starts with #! is mode 100755")
        return 0
    print("These tracked files start with #! but are not executable:", file=sys.stderr)
    for path in missing:
        print(f"  {path}", file=sys.stderr)
    print("Fix: git update-index --chmod=+x <path> for each, then commit.", file=sys.stderr)
    return 1


def main() -> int:
    """Return 0 when the Python roots and the executable bits both pass, else 1."""
    repository_root = Path(__file__).resolve().parent.parent
    roots_code = check_roots(repository_root)
    return max(roots_code, check_exec_bits(repository_root))


def check_roots(repository_root: Path) -> int:
    """Return 0 when every tracked Python file sits under an owned root, else report the strays and return 1."""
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
