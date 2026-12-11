#!/usr/bin/env python3
"""Tell the skills this repository tracks apart from skills/ entries git does not track.

External skills (docs/draft_specs/external-skills.md) are installed into skills/
but never committed, so the repository's checks skip every skills/ entry that
`git ls-files` does not list. Outside a git clone nothing can be told apart, and
every entry counts as tracked.

Run as a command, it prints one path per line for the justfile recipes:

  tracked_skills.py tracked SKILLS_ROOT    the tracked entries that are directories
  tracked_skills.py untracked SKILLS_ROOT  the entries git does not track
  tracked_skills.py roots ROOT...          the roots, with skills/ replaced by its tracked entries
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def tracked_names(skills_root: Path) -> set[str] | None:
    """Return the top-level entry names git tracks under skills_root, or None outside a clone."""
    try:
        result = subprocess.run(["git", "ls-files", "-z", "--", "."], cwd=skills_root,
                                check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return {path.split("/")[0] for path in result.stdout.split("\0") if path}


def untracked_entries(skills_root: Path) -> list[Path]:
    """Return the sorted skills_root entries git does not track; empty outside a clone."""
    tracked = tracked_names(skills_root)
    if tracked is None:
        return []
    return sorted(entry for entry in skills_root.iterdir() if entry.name not in tracked)


def tracked_entries(skills_root: Path) -> list[Path]:
    """Return the sorted tracked skills_root entries that are directories."""
    untracked = untracked_entries(skills_root)
    return sorted(entry for entry in skills_root.iterdir() if entry.is_dir() and entry not in untracked)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("which", choices=("tracked", "untracked", "roots"))
    parser.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args(argv)

    if args.which == "roots":
        entries = [entry for root in args.paths
                   for entry in (tracked_entries(root) if root.as_posix() == "skills" else [root])]
    elif args.which == "untracked":
        entries = untracked_entries(args.paths[0])
    else:
        entries = tracked_entries(args.paths[0])
    for entry in entries:
        print(entry.as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
