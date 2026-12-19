"""The skills_sync.py command line (spec: docs/specs/fleet-setup-check.md#the-command)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import cli_tolerance
from .errors import EXIT_ERROR, FleetError
from .hygiene import GitRunner
from .skills_sync import Job, Scheduler, SchedulerRunner, behind, is_clone, pull, target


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


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the skills_sync.py parser."""
    parser = cli_tolerance.TolerantParser(
        input_example='command: "install"\nat: "07:30"\n', prog="skills_sync.py",
        description="Keep the skills checkout current with upstream main or the private fork's branch.",
        synonyms={"--dryrun": "--dry-run", "--time": "--at"})
    parser.add_argument("command", choices=("pull", "behind", "install", "uninstall"),
                        help="pull: fetch and fast-forward; behind: count commits behind, without fetching; "
                             "install/uninstall: the daily scheduled pull")
    parser.add_argument("--at", help="Daily local time for install, 24-hour HH:MM")
    parser.add_argument("--dry-run", action="store_true", help="Print what install or uninstall would do")
    return parser


def _run(args, io: Io) -> None:
    """Run one command; a failure raises FleetError."""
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
    if args.command == "install" and not args.at:
        raise FleetError("install needs --at HH:MM, the daily local time")
    job = Job(Scheduler(io.system, io.env, io.checkout), args.at or "", io.python, io.scheduler_run, io.uid)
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
