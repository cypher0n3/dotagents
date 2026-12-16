"""Degraded states of the fleet tools, kept only as DEGRADED and RECOVERED lines in the event log.

Each state is `<component>: <what>`. It is written once when it starts, as `DEGRADED <component>: <what>; <detail>`,
and once when it ends, as `RECOVERED <component>: <what>`, never once per tick. The event log is the one record, so
the daemon and the seat watcher see each other's states without a status mirror (R-FLEET-019).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from . import eventlog
from .errors import FleetError

DEGRADED = "DEGRADED "
RECOVERED = "RECOVERED "


def active_states(log_path: Path) -> dict[str, str]:
    """Return each state the event log shows started and not yet recovered, with its detail, oldest first."""
    if not log_path.is_file():
        return {}
    try:
        lines = eventlog.entries(log_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise FleetError(f"cannot read {log_path}: {error.strerror}") from error
    states: dict[str, str] = {}
    for line in lines:
        text = line.split(" ", 1)[1] if " " in line else ""
        if text.startswith(DEGRADED):
            key, _, detail = text.removeprefix(DEGRADED).partition("; ")
            states.setdefault(key, detail)
        elif text.startswith(RECOVERED):
            states.pop(text.removeprefix(RECOVERED), None)
    return states


def record_change(change: Callable[..., None], *args: str) -> str:
    """Apply a degraded-state change; return why the event log did not take it, or "" when it did."""
    try:
        change(*args)
    except FleetError as error:
        return f"degraded state not recorded in the event log: {error}"
    return ""


class DegradedStates:
    """One tool's view of the degraded states: it writes its own starts and recoveries and reads every tool's."""

    def __init__(self, log_path: Path, write: Callable[[str], None]) -> None:
        self.log_path = log_path
        self.write = write

    def enter(self, component: str, what: str, detail: str = "") -> None:
        """Write DEGRADED once when the state starts; while the event log shows it active, later calls write nothing.

        The decision reads the log afresh, so a state whose DEGRADED line rotated out is written again.
        """
        key = f"{component}: {what}"
        if key in active_states(self.log_path):
            return
        detail = " ".join("".join(char if char.isprintable() else " " for char in detail).split())
        self.write(f"{DEGRADED}{key}; {detail}" if detail else f"{DEGRADED}{key}")

    def leave(self, component: str, what: str) -> None:
        """Write RECOVERED once when the state ends; with the state not active, write nothing."""
        key = f"{component}: {what}"
        if key not in active_states(self.log_path):
            return
        self.write(f"{RECOVERED}{key}")

    def warnings(self) -> list[str]:
        """Return one wake-file warning per state any tool has active now, read fresh from the event log."""
        return [f"degraded: {key}" for key in active_states(self.log_path)]
