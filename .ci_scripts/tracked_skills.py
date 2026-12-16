#!/usr/bin/env python3
"""Tell the skills this repository tracks apart from skills/ entries git does not track.

External skills (docs/specs/external-skills.md) are installed into skills/
but never committed, so the repository's checks skip every skills/ entry that
`git ls-files` does not list. Outside a git clone nothing can be told apart, and
every entry counts as tracked.

Run as a command, it prints one path per line for the justfile recipes:

  tracked_skills.py tracked SKILLS_ROOT    the tracked entries that are directories
  tracked_skills.py untracked SKILLS_ROOT  the entries git does not track
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

# Files that systems and editors drop into folders, matched without letter case. Nothing here or in the
# installers counts, copies, or deletes them; .gitignore has the same list.
STRAY_FILES = (".DS_Store", "._*", ".localized", ".directory", ".nfs*", ".fuse_hidden*", "Thumbs.db", "ehthumbs.db",
               "desktop.ini", "*.tmp", "*.bak", "*.backup*", "*~", "*.swp")

# A skill name; use it with fullmatch().
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def is_stray(path: Path) -> bool:
    """Return whether path is a regular file, not a folder or a link, with one of those names."""
    return (any(fnmatch.fnmatchcase(path.name.lower(), pattern.lower()) for pattern in STRAY_FILES)
            and path.is_file() and not path.is_symlink())


def list_entries(folder: Path) -> list[Path]:
    """Return the folder's entries, sorted, without stray files."""
    return sorted(entry for entry in folder.iterdir() if not is_stray(entry))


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
    return [entry for entry in list_entries(skills_root) if entry.name not in tracked]


def tracked_entries(skills_root: Path) -> list[Path]:
    """Return the sorted tracked skills_root entries that are directories."""
    untracked = untracked_entries(skills_root)
    return [entry for entry in list_entries(skills_root) if entry.is_dir() and entry not in untracked]


def main(argv: list[str] | None = None) -> int:
    """Print the requested skills_root entries, one POSIX path per line."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("which", choices=("tracked", "untracked"))
    parser.add_argument("skills_root", type=Path)
    args = parser.parse_args(argv)

    if args.which == "untracked":
        entries = untracked_entries(args.skills_root)
    else:
        entries = tracked_entries(args.skills_root)
    for entry in entries:
        print(entry.as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
