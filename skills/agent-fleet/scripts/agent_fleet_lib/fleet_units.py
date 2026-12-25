"""Which of a fleet's scheduler jobs are up, asked read-only (spec: docs/specs/fleet-rename.md, Checks)."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field

from . import launchd
from .paths import REFERENCES
from .units import Runner


@dataclass
class FleetJobs:
    """A fleet's scheduler jobs that are up, those enabled at login, and why some could not be read."""

    up: list[str] = field(default_factory=list)
    enabled: list[str] = field(default_factory=list)
    unread: str = ""


def fleet_jobs(system: str, run: Runner, fleet: str) -> FleetJobs:
    """Return the state of every shipped unit or job for fleet; a platform with no scheduler has none."""
    if system == "Linux":
        return _systemd_jobs(run, fleet)
    if system == "Darwin":
        return _launchd_jobs(run, fleet)
    return FleetJobs()


def stop_command(system: str, job: str) -> str:
    """Return the command that stops one job fleet_jobs reported as up."""
    return f"launchctl bootout gui/{os.getuid()}/{job}" if system == "Darwin" else f"systemctl --user stop {job}"


def _systemd_jobs(run: Runner, fleet: str) -> FleetJobs:
    names = sorted(path.name.replace("@.", f"@{fleet}.") for path in (REFERENCES / "systemd").glob("*@.*"))
    try:
        code, out, err = run(["systemctl", "--user", "show", "-p", "Id", "-p", "ActiveState", "-p", "UnitFileState",
                              *names])
    except (OSError, subprocess.TimeoutExpired) as error:
        code, out, err = 1, "", str(error)
    if code:
        return FleetJobs(unread=err.strip() or f"systemctl exit {code}")
    found = FleetJobs()
    for block in out.strip().split("\n\n"):
        fields = dict(line.partition("=")[::2] for line in block.splitlines())
        if fields.get("ActiveState", "inactive") not in ("inactive", "failed"):
            found.up.append(fields["Id"])
        if fields.get("UnitFileState", "").startswith("enabled"):
            found.enabled.append(fields["Id"])
    return found


def _launchd_jobs(run: Runner, fleet: str) -> FleetJobs:
    found = FleetJobs()
    for template in sorted((REFERENCES / "launchd").glob("*.plist")):
        label = f"{template.stem}.{fleet}"
        state, detail = launchd.job_state(run, label, os.getuid())
        if state:
            found.up.append(label)
        elif state is None:
            found.unread = detail
    return found
