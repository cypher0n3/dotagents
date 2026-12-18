"""Complete validated known-agent inbox paths, reporting each creation."""

import sys
from pathlib import Path
from typing import TextIO

from .layout import FleetConfigError


def complete(home: Path, inbox: Path, notes: TextIO | None, dry_run: bool) -> None:
    """Create missing directories and the ignore file after all paths have been validated."""
    directories = []
    for directory in (home, inbox, inbox / "read"):
        if directory.exists() and not directory.is_dir():
            raise FleetConfigError(f"{directory} must be a directory")
        missing = []
        while not directory.exists():
            missing.append(directory)
            directory = directory.parent
        if not directory.is_dir():
            raise FleetConfigError(f"{directory} must be a directory")
        directories.extend(path for path in reversed(missing) if path not in directories)
    ignore = inbox / ".gitignore"
    if ignore.exists() and not ignore.is_file():
        raise FleetConfigError(f"{ignore} must be a file")
    paths = [*directories, *([] if ignore.exists() else [ignore])]
    for path in paths:
        if not dry_run and not _create(path, ignore):
            continue
        action = "would create" if dry_run else "created"
        print(f"Note: {action} {path}", file=notes if notes is not None else sys.stderr)


def _create(path: Path, ignore: Path) -> bool:
    """Create one path, returning false when another writer created the same path first."""
    try:
        if path == ignore:
            with path.open("x", encoding="utf-8") as stream:
                stream.write("*\n")
        else:
            path.mkdir()
    except FileExistsError as error:
        if (path == ignore and path.is_file()) or path.is_dir():
            return False
        raise FleetConfigError(f"cannot create {path}: a different path type already exists") from error
    except OSError as error:
        raise FleetConfigError(f"cannot create {path}: {error.strerror or error}") from error
    return True
