"""Child processes with a time limit: a command that hangs is killed with everything it started."""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Mapping

# (exit code, stdout, stderr) of one command.
Completed = tuple[int, str, str]


def run_bounded(argv: list[str], env: Mapping[str, str] | None, timeout: float) -> Completed:
    """Run argv without a shell in its own session and return its exit code and output.

    On timeout the whole process group is killed, so a grandchild holding the pipes cannot keep the caller
    waiting, and subprocess.TimeoutExpired is raised.
    """
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                          start_new_session=True) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.communicate()
            raise
    return proc.returncode, stdout, stderr


def _kill_group(proc: subprocess.Popen) -> None:
    killpg = getattr(os, "killpg", None)
    if killpg is None:  # Windows has no process groups to signal; kill the child alone.
        proc.kill()
        return
    try:
        killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
