"""The skills_sync.py command line (spec: docs/specs/fleet-setup-check.md#the-command)."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, skills_sync_run
from .errors import EXIT_ERROR, FleetError
from .hygiene import GitRunner
from .skills_sync import Job, Scheduler, SchedulerRunner, behind, is_clone, pull, standalone_at, target

_CLOCK = re.compile(r"(\d{1,2}):?(\d{2})")


@dataclass
class Io:
    """Process inputs and outputs, injected so tests use temp clones and never a real scheduler."""

    env: Mapping[str, str]
    checkout: Path
    git: GitRunner
    scheduler_run: SchedulerRunner
    system: str
    python: str
    uid: int
    out: TextIO
    err: TextIO
    installer: Callable[[Path], int]
    now: Callable[[], float]


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the skills_sync.py parser."""
    parser = cli_tolerance.TolerantParser(
        input_example='command: "install"\nat: "07:30"\n', prog="skills_sync.py",
        description="Keep the skills checkout current with upstream main or the private fork's branch.",
        synonyms={"--dryrun": "--dry-run", "--time": "--at"})
    parser.add_argument("command", choices=("pull", "behind", "install", "uninstall"),
                        help="pull: fetch and fast-forward; behind: count commits behind, without fetching; "
                             "install/uninstall: the daily scheduled pull")
    parser.add_argument("--install", action="store_true",
                        help="pull only: refuse a checkout with local changes, then rerun scripts/install.sh after "
                             "the pull and notify the fleet leads (the scheduled run)")
    parser.add_argument("--at", help="Daily local time for install, 24-hour HH:MM; default 30 minutes after the "
                                     "private fork sync, else 05:00")
    parser.add_argument("--dry-run", action="store_true", help="Print what install or uninstall would do")
    return parser


def _sync(io: Io) -> None:
    """The scheduled run: install after every successful pull, moved or not."""
    skills_sync_run.run(skills_sync_run.SyncIo(io.env, io.checkout, io.git, io.installer, io.now, io.out, io.err),
                        "scheduled", install_unmoved=True)


def _repaired_time(text: str, err: TextIO) -> str:
    """Return text with a missing leading zero or colon restored, noting the change; any other text passes on."""
    found = _CLOCK.fullmatch(text.strip())
    if found is None:
        return text
    value = f"{int(found[1]):02d}:{found[2]}"
    if value != text:
        cli_tolerance.note_fix(err, f"read {text} as {value}")
    return value


def _run(args, io: Io) -> None:
    """Run one command; a failure raises FleetError."""
    if args.command == "pull" and args.install:
        _sync(io)
        return
    if args.command in ("pull", "behind") and not is_clone(io.checkout):
        raise FleetError(f"the skills checkout {io.checkout} is not a git clone; nothing to sync")
    if args.command in ("pull", "behind"):
        goal = target(io.git, io.checkout)
        if goal.note:
            print(goal.note, file=io.err)
        if args.command == "pull":
            print(pull(io.git, io.checkout), file=io.out)
            return
        if goal.warning:
            print(goal.warning, file=io.err)
        print(f"{behind(io.git, io.checkout, goal)} commit(s) behind {goal.ref} as last fetched", file=io.out)
        return
    if args.at:
        at = _repaired_time(args.at, io.err)
    else:
        at = standalone_at(io.checkout, io.system, io.env) if args.command == "install" else ""
    job = Job(Scheduler(io.system, io.env, io.checkout), at, io.python, io.scheduler_run, io.uid)
    if args.command == "install":
        job.install(io.out, args.dry_run)
    else:
        job.uninstall(io.out, args.dry_run)


def main(argv: list[str], io: Io) -> int:
    """Parse the command line and run it; a failure prints one Error: line naming the remedy."""
    args = cli_tolerance.parse(build_parser(), argv)
    try:
        _run(args, io)
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return getattr(error, "exit_code", EXIT_ERROR) or EXIT_ERROR
    return 0
