"""Conservative, read-only launchd state inspection (R-FLEET-123); print output is not a stable API."""

from __future__ import annotations

import re
from collections.abc import Callable
import subprocess

from .bounded import Completed

STOPPED = frozenset({"waiting", "not running", "exited", "spawn scheduled"})


def _state(text: str, target: str) -> str:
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


def daemon_state(run: Callable[[list[str]], Completed], fleet: str, uid: int) -> tuple[bool, bool, str, str]:
    """Query this user's exact daemon label; missing, denied, timeout, or new formats never assert down."""
    label = f"fleet-monitor.{fleet}"
    target = f"gui/{uid}/{label}"
    try:
        code, out, err = run(["launchctl", "print", target])
    except (OSError, subprocess.TimeoutExpired) as error:
        code, out, err = 1, "", str(error)
    if code == 113 and re.search(rf'Could not find service "{re.escape(label)}"', err):
        return (False, False, f"{target} not loaded",
                "heartbeat-only on macOS: job not loaded; daemon-down check is skipped")
    state = _state(out, target) if not code else ""
    if state == "running" or state in STOPPED:
        return True, state == "running", f"{target} {state}", ""
    return (False, False, f"{target} unknown (exit {code}): {err.strip() or out.strip()}",
            "launchd state unknown; daemon-down check is skipped")
