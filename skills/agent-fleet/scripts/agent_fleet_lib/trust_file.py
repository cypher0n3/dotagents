"""Safe edits to an operator's trust file (spec: docs/specs/fleet-config.md, The Trust Switch).

The files are the operator's live settings and other processes write them, so an edit changes only what the
caller's change function changes, keeps the file's mode, and replaces the file atomically. It never writes
over content that changed after it was read.
"""

from __future__ import annotations

import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path

from .errors import FleetError

ATTEMPTS = 3


def edit(path: Path, change: Callable[[bytes], bytes | None]) -> bool:
    """Apply change to the file's bytes and replace the file, following a symbolic link to the real file.

    change returns the new bytes, or None for no change, and raises FleetError for content it refuses. When
    the file differs from what change was made from just before the replace, change runs again on the new
    content, and after ATTEMPTS misses the edit is refused. Returns whether the file was replaced.
    """
    real = Path(os.path.realpath(path))
    for _ in range(ATTEMPTS):
        base = _read(real)
        new = change(base)
        if new is None or new == base:
            return False
        if _replace_unchanged(real, base, new):
            return True
    raise FleetError(f"{real} kept changing while it was being updated; nothing was written")


def _read(real: Path) -> bytes:
    try:
        return real.read_bytes()
    except OSError as error:
        raise FleetError(f"cannot read {real}: {error.strerror or error}") from error


def _replace_unchanged(real: Path, base: bytes, new: bytes) -> bool:
    """Write new beside the file, then replace the file unless it no longer holds base."""
    temporary = ""
    try:
        mode = stat.S_IMODE(real.stat().st_mode)
        handle, temporary = tempfile.mkstemp(dir=real.parent, prefix=f".{real.name}.", suffix=".tmp")
        with os.fdopen(handle, "wb") as out:
            out.write(new)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temporary, mode)
        if real.read_bytes() != base:
            return False
        os.replace(temporary, real)
        temporary = ""
        return True
    except OSError as error:
        raise FleetError(f"cannot update {real}: {error.strerror or error}") from error
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
