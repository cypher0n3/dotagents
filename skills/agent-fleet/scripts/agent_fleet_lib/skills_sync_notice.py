"""Tell the leads what a skills sync changed (spec: docs/specs/fleet-setup-check.md#the-command)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from . import admiral_role, armada_policy, cli_tolerance, fleet_config, mail
from .errors import FleetError
from .hygiene import GitRunner
from .policy import PolicyStore, crew_fleets
from .workroot import config_for

SENDER = "skills-sync"
UPDATE_SUBJECT = "Skills checkout updated"
FAILURE_SUBJECT = "Skills checkout sync failed"


def update_text(git: GitRunner, checkout: Path, old: str, new: str) -> str:
    """Return the update notice: the range, the commit subjects, and the skills and docs touched, each capped."""
    span = f"{old[:12]}..{new[:12]}"
    pointer = f"git -C {checkout} log {span}"
    subjects = git(["log", "--format=%h %s", f"{old}..{new}"], checkout).splitlines()
    changed = git(["diff", "--name-only", old, new], checkout).splitlines()
    touched = sorted({"/".join(path.split("/")[:2]) if path.startswith("skills/") else path
                      for path in changed if path.startswith(("skills/", "docs/"))})
    return "\n".join([
        f"The skills checkout {checkout} moved {span} and was reinstalled.", "", "Commits:",
        *cli_tolerance.output.cap(subjects, False, pointer), "", "Skills and docs touched:",
        *(cli_tolerance.output.cap(touched, False, pointer) or ["none"]), "",
        "Review the updates and tell your fleet what matters to its work.", ""])


def failure_text(checkout: Path, reason: str, how: str) -> str:
    """Return the short failure notice for the admiral; how names the run, scheduled or kickoff."""
    return f"The {how} sync of the skills checkout {checkout} failed: {reason}\n"


def recipients(env: Mapping[str, str], home: Path, admiral_only: bool,
               err: TextIO) -> list[tuple[str, fleet_config.FleetConfig]]:
    """Return each lead once with the fleet configuration that delivers to it: the admiral, then the captains."""
    found: dict[str, tuple[str, fleet_config.FleetConfig]] = {}
    for fleet, directory in crew_fleets(env, home):
        try:
            loaded = PolicyStore(directory).load_valid()
            configs = [(captain["name"], config_for({**env, "FLEET_MONITOR_FLEET": fleet},
                                                    Path(captain["work_area"]), work_root=Path(captain["work_area"])))
                       for captain in armada_policy.captains(loaded)]
        except FleetError as error:
            print(f"Warning: cannot read fleet {fleet} to notify its leads: {error}", file=err)
            continue
        admiral = admiral_role.name(loaded)
        if admiral and configs:
            found.setdefault(admiral.casefold(), (admiral, configs[0][1]))
        elif admiral:
            print(f"Warning: cannot notify admiral {admiral}: fleet {fleet} has no captain work area", file=err)
        if not admiral_only:
            for name, config in configs:
                found.setdefault(name.casefold(), (name, config))
    return list(found.values())


def send(env: Mapping[str, str], subject: str, text: str, *, now: float, out: TextIO, err: TextIO,
         admiral_only: bool = False) -> None:
    """Deliver text to each lead's inbox; a lead that cannot be reached is a Warning line and the rest still go."""
    leads = recipients(env, Path(env["HOME"]), admiral_only, err)
    if not leads:
        print(f"Note: no {'admiral' if admiral_only else 'admiral or captain'} is configured on this host to notify",
              file=err)
    for name, config in leads:
        try:
            path = mail.deliver(config, name, SENDER, text, subject=subject, now=now, notes=err)
        except (FleetError, fleet_config.FleetConfigError) as error:
            print(f"Warning: cannot notify {name}: {error}", file=err)
            continue
        print(f"notified {name}: {path}", file=out)
