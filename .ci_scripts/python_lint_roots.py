#!/usr/bin/env python3
"""Print the paths the Python checks walk, one per line, for the roots given as arguments.

The skills root is expanded to the entries tracked_skills.py reports as tracked, without
skills/synced, Claude Code's untracked synced-skill cache, so neither that cache nor external
skills are ever checked.
Roots listed in the optional .ci_scripts/extra_python_roots file are appended to the arguments.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path, PurePosixPath

from tracked_skills import tracked_entries

SKILLS_ROOT = "skills"
IGNORED_SKILL_ENTRIES = ("synced",)
EXTRA_ROOTS_FILE = ".ci_scripts/extra_python_roots"
JUSTFILE_ROOTS = re.compile(r'^python_roots := "([^"]*)"$', re.MULTILINE)


def extra_roots(base: Path) -> list[str]:
    """Return the roots listed in the extras file under base, ignoring blank lines and # comments.

    A missing file means no extras. A listed root that does not exist, is absolute, or resolves
    outside base raises ValueError naming it.
    """
    extras_file = base / EXTRA_ROOTS_FILE
    if not extras_file.is_file():
        return []
    roots = []
    for line in extras_file.read_text(encoding="utf-8").splitlines():
        entry = line.split("#", 1)[0].strip()
        if not entry:
            continue
        root = PurePosixPath(entry).as_posix()
        if PurePosixPath(root).is_absolute() or not (base / root).resolve().is_relative_to(base.resolve()):
            raise ValueError(f"{EXTRA_ROOTS_FILE} lists {entry}, which is outside the repository")
        if not (base / root).exists():
            raise ValueError(f"{EXTRA_ROOTS_FILE} lists {entry}, which does not exist")
        roots.append(root)
    return roots


def owned_roots(base: Path) -> list[str]:
    """Return the justfile's python_roots under base followed by the extra roots."""
    match = JUSTFILE_ROOTS.search((base / "justfile").read_text(encoding="utf-8"))
    if match is None:
        raise ValueError("justfile does not define python_roots")
    return match.group(1).split() + extra_roots(base)


def lint_paths(roots: list[str], base: Path) -> list[str]:
    """Return the roots relative to base, with the skills root replaced by its checked subdirectories."""
    paths: list[str] = []
    for root in roots:
        if root != SKILLS_ROOT:
            paths.append(root)
            continue
        for entry in tracked_entries(base / root):
            if entry.name not in IGNORED_SKILL_ENTRIES:
                paths.append(f"{root}/{entry.name}")
    return paths


def main(argv: list[str] | None = None) -> int:
    """Print the expanded paths for the command-line and extra roots, relative to the current directory."""
    base = Path.cwd()
    try:
        roots = (sys.argv[1:] if argv is None else argv) + extra_roots(base)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    for path in lint_paths(roots, base):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
