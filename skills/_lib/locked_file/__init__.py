"""Locked read-modify-write of one file, standard library only.

`locked(path)` holds an exclusive lock on a `.lock` sidecar of the file's resolved path
from before the caller reads the file until after it writes it, and `write_text_atomic`
replaces the file in one rename. docs/specs/yaml-lite.md describes the contract.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: the exclusive-create lock below is used instead.
    fcntl = None

__all__ = ["LockTimeout", "locked", "write_text_atomic"]

RETRY_SECONDS = 0.05


class LockTimeout(OSError):
    """The lock stayed held by another writer for longer than the timeout."""


def lock_path(path: Path) -> Path:
    """Return the lock sidecar for path, beside the file that path resolves to."""
    real = Path(path).resolve()
    return real.with_name(real.name + ".lock")


@contextlib.contextmanager
def locked(path: Path, timeout: float = 30.0, stale_after: float = 60.0) -> Iterator[Path]:
    """Hold the exclusive lock for path while the block runs; yield the resolved path.

    With flock the system releases the lock when the holder dies. Without it, the lock is
    a file created exclusively, and one older than stale_after seconds is taken as left by
    a dead writer and removed. Either way, temporary files a dead writer left are swept
    once the lock is held.
    """
    sidecar = lock_path(path)
    if fcntl is not None:
        manager = _flock(sidecar, timeout)
    else:
        manager = _exclusive_file(sidecar, timeout, stale_after)
    with manager:
        real = Path(path).resolve()
        _sweep_temp_files(real)
        yield real


@contextlib.contextmanager
def _flock(sidecar: Path, timeout: float) -> Iterator[None]:
    """Hold flock on sidecar, polling until timeout; the system drops it when this process ends."""
    fd = os.open(sidecar, os.O_CREAT | os.O_RDWR, 0o666)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as e:
                if time.monotonic() >= deadline:
                    raise LockTimeout(f"timed out waiting for the lock on {sidecar}") from e
                time.sleep(RETRY_SECONDS)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def _exclusive_file(sidecar: Path, timeout: float, stale_after: float) -> Iterator[None]:
    """Hold the lock as a sidecar created exclusively with this writer's token, for systems without flock."""
    deadline = time.monotonic() + timeout
    token = f"{os.getpid()} {uuid.uuid4().hex}\n"
    while True:
        try:
            fd = os.open(sidecar, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
            break
        except FileExistsError as e:
            _remove_if_stale(sidecar, stale_after)
            if time.monotonic() >= deadline:
                raise LockTimeout(f"timed out waiting for the lock on {sidecar}") from e
            time.sleep(RETRY_SECONDS)
    try:
        os.write(fd, token.encode())
        os.close(fd)
        yield
    finally:
        _release(sidecar, token)


def _release(sidecar: Path, token: str) -> None:
    """Remove the sidecar only while it still holds this writer's token.

    A holder that outlived stale_after may have lost the lock to a waiter; it then leaves the new holder's lock alone.
    """
    try:
        if sidecar.read_text(encoding="utf-8") == token:
            sidecar.unlink()
    except FileNotFoundError:
        pass


def _is_stale(path: Path, stale_after: float) -> bool:
    """Return whether path was last changed more than stale_after seconds ago."""
    return time.time() - path.stat().st_mtime > stale_after


def _remove_if_stale(sidecar: Path, stale_after: float) -> None:
    """Remove a stale sidecar while holding a breaker file, so two waiters never both break one lock.

    Only the waiter that creates the breaker exclusively may remove the sidecar, and it checks staleness again
    once it holds the breaker, so a fresh lock another waiter just took is never removed. A breaker older than
    stale_after was left by a waiter that died mid-break and is removed.
    """
    try:
        if not _is_stale(sidecar, stale_after):
            return
    except FileNotFoundError:
        return
    breaker = sidecar.with_name(sidecar.name + ".break")
    try:
        os.close(os.open(breaker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666))
    except FileExistsError:
        with contextlib.suppress(FileNotFoundError):
            if _is_stale(breaker, stale_after):
                breaker.unlink()
        return
    try:
        if _is_stale(sidecar, stale_after):
            sidecar.unlink()
    except FileNotFoundError:
        pass
    finally:
        breaker.unlink(missing_ok=True)


def _temp_prefix(real: Path) -> str:
    """Return the name prefix of write_text_atomic's temporary files for real."""
    return f".{real.name}."


def _sweep_temp_files(real: Path) -> None:
    """Remove temporary files a dead writer left beside real; the caller holds the lock."""
    for leftover in real.parent.glob(_temp_prefix(real) + "*.tmp"):
        leftover.unlink(missing_ok=True)


def write_text_atomic(path: Path, text: str, check: Callable[[Path], None] | None = None,
                      mode: int | None = None) -> None:
    """Replace the file path resolves to with text in one rename, synced to disk.

    The text goes to a temporary file beside the target with mode when given, else the target's
    permissions, or the umask's for a new file; the temporary file and then the directory are synced
    so the rename survives a crash. On failure the target is unchanged.

    check, when given, is called with the synced temporary file before the rename; an exception it raises
    leaves the target unchanged and removes the temporary file.
    """
    real = Path(path).resolve()
    with tempfile.NamedTemporaryFile(mode="w", dir=real.parent, prefix=_temp_prefix(real), suffix=".tmp",
                                     delete=False, encoding="utf-8", newline="") as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            tmp_path.unlink(missing_ok=True)
            raise
    try:
        if check is not None:
            check(tmp_path)
        if mode is None:
            mode = real.stat().st_mode if real.exists() else _new_file_mode()
        tmp_path.chmod(mode)
        os.replace(tmp_path, real)
    finally:
        tmp_path.unlink(missing_ok=True)
    _fsync_directory(real.parent)


def _fsync_directory(directory: Path) -> None:
    """Sync directory so a rename inside it survives a crash."""
    flags = getattr(os, "O_DIRECTORY", None)
    if flags is None:  # Windows cannot open a directory; NTFS journals the rename itself.
        return
    fd = os.open(directory, os.O_RDONLY | flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _new_file_mode() -> int:
    """Return the mode a new file gets under the current umask."""
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask
