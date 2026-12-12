"""Locked writes for the fleet's durable files, through the shared skills/_lib/locked_file helper."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from . import locked_file
from .errors import FleetError


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the shared exclusive lock for path from before the read until after the write."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise FleetError(f"cannot create {path.parent}: {error.strerror}") from error
    try:
        with locked_file.locked(path):
            yield
    except locked_file.LockTimeout as error:
        raise FleetError(f"cannot lock {path}: {error}") from error


@contextmanager
def single_instance(lock: Path, refuse: Callable[[str], FleetError]) -> Iterator[None]:
    """Hold <lock>.lock for the caller's lifetime without waiting; a held lock raises refuse(reason)."""
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise FleetError(f"cannot create {lock.parent}: {error.strerror}") from error
    with ExitStack() as stack:
        try:
            stack.enter_context(locked_file.locked(lock, timeout=0))
        except locked_file.LockTimeout as error:
            raise refuse(str(error)) from error
        yield


def prune_backups(path: Path, keep: int) -> list[Path]:
    """Delete all but the newest keep files named <path.name>.bak-*; return the deleted paths."""
    backups = sorted(path.parent.glob(f"{path.name}.bak-*"))
    doomed = backups[:max(len(backups) - keep, 0)]
    for old in doomed:
        old.unlink()
    return doomed
