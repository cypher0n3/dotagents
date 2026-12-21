"""Read-only questions to the platform scheduler about the daemon and herdr units (spec: Outside Watchdog).

Nothing here starts, stops, enables, or signals a unit; it only asks systemctl or launchctl for state.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from . import launchd
from .bounded import Completed, run_bounded

TIMEOUT_SECONDS = 10
Runner = Callable[[list[str]], Completed]


def real_runner(argv: list[str]) -> Completed:
    """Run a scheduler query without a shell, bounded by TIMEOUT_SECONDS; a missing command is exit 127."""
    try:
        return run_bounded(argv, None, TIMEOUT_SECONDS)
    except FileNotFoundError as error:
        return 127, "", str(error)


@dataclass
class UnitState:
    """Enabled (loaded on launchd) and running, with scheduler evidence and any skipped-check note."""

    enabled: bool
    running: bool
    detail: str
    note: str = ""


def daemon_unit(fleet: str) -> str:
    """Return the daemon's systemd unit name for fleet."""
    return f"fleet-monitor@{fleet}.service"


def systemd_state(run: Runner, unit: str) -> UnitState:
    """Ask systemctl --user is-enabled and is-active for unit."""
    enabled = run(["systemctl", "--user", "is-enabled", unit])[1].strip() or "unknown"
    active = run(["systemctl", "--user", "is-active", unit])[1].strip() or "unknown"
    return UnitState(enabled.startswith("enabled"), active == "active", f"{unit} {enabled}, {active}")


def daemon_state(system: str, run: Runner, fleet: str) -> UnitState:
    """Return the daemon's platform state, or an unknown state where no scheduler is supported."""
    if system == "Linux":
        return systemd_state(run, daemon_unit(fleet))
    if system == "Darwin":
        return UnitState(*launchd.daemon_state(run, fleet, os.getuid()))
    return UnitState(False, False, daemon_check_note(system))


def elapsed_seconds(text: str) -> int | None:
    """Return the seconds in a ps etime value, [[dd-]hh:]mm:ss, or None when it has another form."""
    days, _, clock = text.strip().rpartition("-")
    parts = clock.split(":")
    if not 2 <= len(parts) <= 3 or not all(part.isdigit() for part in [*parts, *([days] if days else [])]):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds + int(days or 0) * 86400


def daemon_uptime(system: str, run: Runner, fleet: str) -> int | None:
    """Return how long the scheduler's daemon process has run, or None when its process ID or age is unknown."""
    if system == "Linux":
        pid = run(["systemctl", "--user", "show", "-p", "MainPID", "--value", daemon_unit(fleet)])[1].strip()
    elif system == "Darwin":
        pid = launchd.daemon_pid(run, fleet, os.getuid())
    else:
        return None
    if not pid.isdigit() or not int(pid):
        return None
    code, out, _ = run(["ps", "-o", "etime=", "-p", pid])
    return None if code else elapsed_seconds(out)


def daemon_check_note(system: str, state: UnitState | None = None) -> str:
    """Return why the daemon-down check is skipped on this platform, or '' where it runs."""
    if system == "Linux":
        return ""
    if system == "Darwin":
        return state.note if state else "launchd state unknown; daemon-down check is skipped"
    return f"heartbeat-only on {system}: no supported scheduler, so the daemon-down check is skipped"


def ordering_cycle(run: Runner, fleet: str) -> list[str] | None:
    """Return the units systemd-analyze --user verify reports in an ordering cycle; None when it cannot run."""
    code, out, err = run(["systemd-analyze", "--user", "verify", "default.target", daemon_unit(fleet)])
    if code == 127:
        return None
    units: list[str] = []
    for line in (out + err).splitlines():
        if "Found ordering cycle on " in line or "Found dependency on " in line:
            unit = line.rsplit(" on ", 1)[1].strip().split("/", 1)[0]
            if unit not in units:
                units.append(unit)
    return units


def herdr_unit_info(system: str, run: Runner) -> str:
    """Return herdr.service's state as information only; it is never a reason to alert."""
    if system != "Linux":
        return "not checked"
    code, out, err = run(["systemctl", "--user", "is-active", "herdr.service"])
    return out.strip() or err.strip() or f"exit {code}"
