#!/usr/bin/env python3
"""Print the paths the Python checks walk, one per line, for the roots given as arguments.

The skills root is expanded to its real subdirectories so that skills/synced, Claude Code's
untracked synced-skill cache, and links to skills another tool manages are never checked.
"""

from __future__ import annotations

import sys
from pathlib import Path

SKILLS_ROOT = "skills"
IGNORED_SKILL_ENTRIES = ("synced",)


def lint_paths(roots: list[str], base: Path) -> list[str]:
    """Return the roots relative to base, with the skills root replaced by its checked subdirectories."""
    paths: list[str] = []
    for root in roots:
        if root != SKILLS_ROOT:
            paths.append(root)
            continue
        for entry in sorted((base / root).iterdir()):
            if entry.is_dir() and not entry.is_symlink() and entry.name not in IGNORED_SKILL_ENTRIES:
                paths.append(f"{root}/{entry.name}")
    return paths


def main(argv: list[str] | None = None) -> int:
    """Print the expanded paths for the roots on the command line, relative to the current directory."""
    for path in lint_paths(sys.argv[1:] if argv is None else argv, Path.cwd()):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
