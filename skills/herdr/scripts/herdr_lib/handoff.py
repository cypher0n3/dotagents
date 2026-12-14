"""Hand a kept message to the pane's background deliverer, one deliverer per pane.

See references/safe-send.md, Background Delivery. The deliverer holds an exclusive flock on the pane's
deliverer.lock for as long as it runs; the kernel drops the lock when the process ends, so a crashed
deliverer never leaves a stale lock behind.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from . import pending

try:
    import fcntl
except ImportError:  # Windows: no deliverer, so a refused message stays saved and the caller is told.
    fcntl = None

HERDR_SEND = Path(__file__).resolve().parent.parent / "herdr_send.py"
LOCK_NAME = "deliverer.lock"
LOG_NAME = "deliverer.log"


def log_path() -> Path:
    """The deliverer log, under the XDG state root beside the saved messages."""
    return pending.state_root() / LOG_NAME


def log(pane_id: str, event: str, detail: str = "") -> None:
    """Append one deliverer event line; a log failure goes to stderr and never stops delivery."""
    line = f"{pending.iso(time.time())} {pane_id} {event}" + (f" {detail}" if detail else "") + "\n"
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as e:
        print(f"herdr_send deliverer log failed: {e}: {line}", file=sys.stderr)


class PaneLock:
    """The pane's deliverer lock, held by the one running deliverer."""

    def __init__(self, store: pending.PaneStore):
        self.path = store.dir / LOCK_NAME
        self.fd: int | None = None

    def acquire(self) -> bool:
        """Take the lock without blocking; False when another deliverer holds it. Raises OSError without flock."""
        if fcntl is None:
            raise OSError("background delivery needs a Unix-like system")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        self.fd = fd
        return True

    def release(self) -> None:
        """Drop the lock."""
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


def deliverer_running(store: pending.PaneStore) -> bool:
    """True when a deliverer holds the pane's lock now."""
    lock = PaneLock(store)
    if not lock.acquire():
        return True
    lock.release()
    return False


def spawn_detached(argv: list[str], log_file: Path) -> None:
    """Start argv in a new session (setsid, like start_new_session), stderr appended to log_file.

    Stdout, which carries the JSON report, goes to /dev/null: the log holds one line per event, written by log().
    """
    actions = [
        (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
        (os.POSIX_SPAWN_OPEN, 1, os.devnull, os.O_WRONLY, 0),
        (os.POSIX_SPAWN_OPEN, 2, str(log_file), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600),
    ]
    os.posix_spawn(argv[0], argv, dict(os.environ), file_actions=actions, setsid=True)


def start_deliverer(store: pending.PaneStore) -> str:
    """Start the pane's deliverer unless one runs; return 'running' or 'started'. Raises OSError."""
    if deliverer_running(store):
        return "running"
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    spawn_detached([sys.executable, str(HERDR_SEND), "deliver", store.pane_id], path)
    log(store.pane_id, "started")
    return "started"
