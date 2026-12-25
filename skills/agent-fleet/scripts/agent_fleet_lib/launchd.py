"""Conservative, read-only launchd state inspection (R-FLEET-123); print output is not a stable API."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable

from .bounded import Completed


def service_state(text: str, target: str) -> str:
    """Read exactly one outer service state; nested properties and unfamiliar shapes cannot prove down."""
    lines = text.strip().splitlines()
    if not lines or lines[0].strip() != f"{target} = {{" or lines[-1].strip() != "}":
        return ""
    depth, states = 1, []
    for line in lines[1:-1]:
        field = line.strip()
        if depth == 1 and field.startswith("state = "):
            states.append(field.removeprefix("state = "))
        depth += field.count("{") - field.count("}")
        if depth < 1:
            return ""
    return states[0] if depth == 1 and len(states) == 1 else ""


def service_pid(text: str, target: str) -> str:
    """Read the outer service's pid field, or '' when the answer has no single outer pid."""
    lines = text.strip().splitlines()
    if not lines or lines[0].strip() != f"{target} = {{":
        return ""
    depth, pids = 1, []
    for line in lines[1:]:
        field = line.strip()
        if depth == 1 and field.startswith("pid = "):
            pids.append(field.removeprefix("pid = "))
        depth += field.count("{") - field.count("}")
    return pids[0] if len(pids) == 1 else ""


def daemon_pid(run: Callable[[list[str]], Completed], fleet: str, uid: int) -> str:
    """Return the running daemon job's process ID from this user's launchd, or '' when it cannot be read."""
    target = f"gui/{uid}/fleet-monitor.{fleet}"
    try:
        code, out, _ = run(["launchctl", "print", target])
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return "" if code else service_pid(out, target)


def job_state(run: Callable[[list[str]], Completed], label: str, uid: int) -> tuple[str | None, str]:
    """Return a job's outer state, "" when it is not loaded, or None when launchd's answer is unreadable, with a
    description."""
    target = f"gui/{uid}/{label}"
    try:
        code, out, err = run(["launchctl", "print", target])
    except (OSError, subprocess.TimeoutExpired) as error:
        code, out, err = 1, "", str(error)
    if code == 113 and re.search(rf'Could not find service "{re.escape(label)}"', err):
        return "", f"{target} not loaded"
    state = service_state(out, target) if not code else ""
    if state:
        return state, f"{target} {state}"
    return None, f"{target} unknown (exit {code}): {err.strip() or out.strip()}"


def daemon_state(run: Callable[[list[str]], Completed], fleet: str, uid: int) -> tuple[bool, bool, str, str]:
    """Query this user's exact daemon label; missing, denied, timeout, or new formats never assert down."""
    state, detail = job_state(run, f"fleet-monitor.{fleet}", uid)
    if state:
        return True, state == "running", detail, ""
    if state is None:
        return False, False, detail, "launchd state unknown; daemon-down check is skipped"
    return False, False, detail, "heartbeat-only on macOS: job not loaded; daemon-down check is skipped"
