"""The skills-sync area of the setup check (spec: docs/specs/fleet-setup-check.md#skills-sync)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .setup_report import INFO, MISSING, PRESENT, WRONG, Report, step
from .skills_sync import SCRIPT, Scheduler, effective, hand_made_jobs, is_clone, standalone_at

AREA = "skills-sync"
ITEM = "skills-sync"
WHY = "Agents follow the skills in this checkout; an old checkout runs old rules."


def _ask(checkout: Path) -> dict:
    """Return the step that asks how to keep the checkout current."""
    return step(WHY, f"How should the skills checkout {checkout} stay current with upstream main, or with the "
                     "private fork's branch when one is in use? Pulls only fast-forward.",
                "Scheduled: a daily pull at a time you choose, by launchd or systemd "
                "(record setup.skills_sync: scheduled and setup.skills_sync_at: \"HH:MM\")",
                "Kickoff: a pull at each captain kickoff (record setup.skills_sync: kickoff)",
                "Manual: you pull by hand, and kickoff reports how far behind it is "
                "(record setup.skills_sync: manual)")


def _with_jobs(detail: str, jobs: list[Path]) -> str:
    """Return detail, followed by the hand-made sync jobs that installing would run beside its own."""
    if not jobs:
        return detail
    return f"{detail}; hand-made sync jobs found, which would run beside an installed one: " + ", ".join(
        str(path) for path in jobs)


def _install_step(command: str, jobs: list[Path]) -> dict:
    """Return the step that installs the daily pull, first asking to replace any hand-made sync jobs."""
    why = "The recorded daily pull does not run until its job is installed."
    if not jobs:
        return step(why, f"Install the daily pull now with {command}?", "Yes, run it", "No, not now")
    return step(why, f"Replace the hand-made sync jobs ({', '.join(path.name for path in jobs)}): stop and remove "
                     f"them by hand, then install the daily pull with {command}?",
                "Yes, replace them and install", "No, keep them and do not install")


def check_skills_sync(setup: Mapping, checkout: Path, system: str, env: Mapping[str, str], report: Report, *,
                      standalone: bool = False) -> None:
    """Report the answer in force and, for a scheduled one, whether its scheduler file exists; nothing is started.

    A standalone captain with no recorded answer takes the daily pull instead of being asked (R-ROLE-026).
    """
    if not is_clone(checkout):
        report.add(AREA, ITEM, INFO, f"the skills checkout {checkout} is not a git clone; nothing to sync")
        return
    default_at = standalone_at(checkout, system, env) if standalone else ""
    answer, at, problem = effective(setup, standalone, default_at)
    if problem:
        report.add(AREA, ITEM, WRONG, problem, _ask(checkout))
        return
    if not answer:
        report.add(AREA, ITEM, MISSING, _with_jobs("no setup.skills_sync answer is recorded",
                                                   hand_made_jobs(system, env)), _ask(checkout))
        return
    if answer != "scheduled":
        report.add(AREA, ITEM, PRESENT, f"setup.skills_sync: {answer}")
        return
    scheduler = Scheduler(system, env, checkout)
    if not scheduler.files():
        report.add(AREA, ITEM, INFO, f"no supported scheduler on {system}; schedule {SCRIPT} pull by hand at {at}")
    elif scheduler.installed():
        report.add(AREA, ITEM, PRESENT, f"scheduled daily at {at} by {scheduler.files()[-1]}")
    else:
        jobs = hand_made_jobs(system, env)
        detail = f"setup.skills_sync is scheduled at {at}, but {scheduler.files()[-1]} does not exist"
        report.add(AREA, ITEM, MISSING, _with_jobs(detail, jobs),
                   _install_step(f"python3 {SCRIPT} install --at {at}", jobs))
