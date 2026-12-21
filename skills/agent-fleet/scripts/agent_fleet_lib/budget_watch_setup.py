"""Read-only watch timer setup finding (Fleet Budget: Timers and Setup)."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

from . import budget, launchd, paths, units
from .errors import FleetError
from .policy import PolicyStore
from .setup_report import MISSING, PRESENT, WRONG, Report, step

JOB = "quartermaster-budget-watch"


def check(system: str, run: units.Runner, fleet: str | None, *, env: Mapping[str, str], home: Path,
          report: Report) -> None:
    """Report pools with no active watch timer; do not install, enable, or start anything."""
    if not fleet:
        return
    directory = paths.find_config_dir(env, home, fleet)
    if not (directory / "policy.yaml").is_file():
        return
    try:
        policy = PolicyStore(directory).load_valid()
    except FleetError as error:
        report.add("daemon", "budget-watch", WRONG, f"cannot check budget watch for {fleet}: {error}")
        return
    if not budget.pools(policy):
        return
    try:
        active, detail = _active(system, run, fleet)
    except (OSError, subprocess.TimeoutExpired) as error:
        active, detail = False, str(error)
    report.add("daemon", "budget-watch", PRESENT if active else MISSING,
               f"fleet {fleet} budget watch: {detail}",
               step("Declared budget pools need a watch every five minutes.",
                    "Install and activate the budget watch timer?",
                    "Follow references/fleet-monitor-setup.md", "Leave it for now"))


def _active(system: str, run: units.Runner, fleet: str) -> tuple[bool, str]:
    if system == "Linux":
        state = units.systemd_state(run, f"{JOB}@{fleet}.timer")
        return state.running, state.detail
    if system == "Darwin":
        label = f"{JOB}.{fleet}"
        target = f"gui/{os.getuid()}/{label}"
        code, out, err = run(["launchctl", "print", target])
        if code or not launchd.service_state(out, target):
            return False, f"{target} not active or unreadable: {err.strip() or out.strip()}"
        code, out, err = run(["launchctl", "print-disabled", f"gui/{os.getuid()}"])
        disabled = bool(re.search(rf'"{re.escape(label)}"\s*=>\s*(?:true|disabled)\b', out))
        active = not code and not disabled
        return active, f"{target} {'loaded' if active else 'disabled or unreadable'} {err.strip()}".strip()
    return False, f"cannot verify an active timer on {system}"
