"""The herdr server instance, `<pid>:<start time>`, read from the operating system (spec: Captain Lookup Order).

Herdr reports neither its server's pid nor its start time, so the daemon finds the process that listens on the
socket `herdr status --json` names: on Linux from /proc, elsewhere (macOS) with `lsof -t` for the pid and
`ps -o lstart=` for the start time, both without a shell and time-bounded. Where that cannot be read the instance is
empty with a note saying why, and an empty instance never matches a remembered anchor.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .bounded import Completed, run_bounded

PROC = Path("/proc")
LISTENING = "00010000"
# /proc/<pid>/stat field 22, counted after the ")" that ends the command name.
START_TIME_FIELD = 19
COMMAND_TIMEOUT_SECONDS = 10.0
Runner = Callable[[list[str]], Completed]


@dataclass(frozen=True)
class Instance:
    """The server instance, empty when unreadable, with a note naming why."""

    value: str
    note: str = ""


def run_command(argv: list[str]) -> Completed:
    """Run argv without a shell, bounded; a command that cannot start or hangs reads as a failure."""
    try:
        return run_bounded(argv, None, COMMAND_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, "", str(error)


def _listening_inodes(proc: Path, socket: str) -> set[str]:
    """Return the inodes of the listening Unix sockets bound to the socket path."""
    inodes = set()
    for line in (proc / "net" / "unix").read_text(encoding="utf-8").splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 8 and fields[3] == LISTENING and fields[7] == socket:
            inodes.add(fields[6])
    return inodes


def _owner(proc: Path, inodes: set[str]) -> str:
    """Return the pid of the first process holding one of the socket inodes, else an empty string."""
    targets = {f"socket:[{inode}]" for inode in inodes}
    for entry in sorted(proc.iterdir()):
        if not entry.name.isdigit():
            continue
        try:
            links = {os.readlink(fd) for fd in (entry / "fd").iterdir()}
        except OSError:
            continue
        if links & targets:
            return entry.name
    return ""


def _start_time(proc: Path, pid: str) -> str:
    text = (proc / pid / "stat").read_text(encoding="utf-8")
    return text.rsplit(")", 1)[1].split()[START_TIME_FIELD]


def _linux(socket: str, proc: Path) -> Instance:
    inodes = _listening_inodes(proc, socket)
    pid = _owner(proc, inodes) if inodes else ""
    if not pid:
        return Instance("", f"no process found listening on {socket}")
    return Instance(f"{pid}:{_start_time(proc, pid)}")


def _portable(socket: str, run: Runner) -> Instance:
    code, stdout, stderr = run(["lsof", "-t", "--", socket])
    pid = next(iter(stdout.split()), "")
    if code or not pid.isdigit():
        return Instance("", f"lsof found no server on {socket}: {stderr.strip() or f'exit {code}'}")
    code, stdout, stderr = run(["ps", "-o", "lstart=", "-p", pid])
    if code or not stdout.strip():
        return Instance("", f"ps cannot read the start time of pid {pid}: {stderr.strip() or f'exit {code}'}")
    return Instance(f"{pid}:{stdout.strip()}")


def instance(socket: str, proc: Path = PROC, run: Runner = run_command) -> Instance:
    """Return the instance `<pid>:<start time>` of the process listening on socket, empty with a note when unknown."""
    if not socket:
        return Instance("", "herdr status names no server socket")
    try:
        if (proc / "net" / "unix").is_file():
            return _linux(socket, proc)
        return _portable(socket, run)
    except (OSError, IndexError) as error:
        return Instance("", f"server instance unreadable: {error}")
