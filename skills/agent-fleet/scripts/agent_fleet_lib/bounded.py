"""Child processes with a time limit: a command that hangs is killed with everything it started."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Callable, Mapping

from . import cli_tolerance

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


class Rejected(cli_tolerance.ToolError):
    """The caller stopped the child because the pane showed the start was refused."""


def run_polled(argv: list[str], env: Mapping[str, str] | None, timeout: float,
               reject: Callable[[], str]) -> Completed:
    """Run argv, asking reject on each poll. A rejection or a timeout kills the process group."""
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                          start_new_session=True) as proc:
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            reason = reject()
            if reason:
                _kill_group(proc)
                proc.communicate()
                raise Rejected(reason)
            if time.monotonic() >= deadline:
                _kill_group(proc)
                proc.communicate()
                raise subprocess.TimeoutExpired(argv, timeout)
            time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
        stdout, stderr = proc.communicate()
    return proc.returncode or 0, stdout, stderr


def _kill_group(proc: subprocess.Popen) -> None:
    killpg = getattr(os, "killpg", None)
    if killpg is None:  # Windows has no process groups to signal; kill the child alone.
        proc.kill()
        return
    try:
        killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
