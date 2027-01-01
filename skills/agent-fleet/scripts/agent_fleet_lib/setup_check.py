"""The fleet setup check: report what is present, missing, or wrong (spec: docs/specs/fleet-setup-check.md)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import budget_watch_setup, captain_names, cli_tolerance, units
from .errors import EXIT_ERROR, FleetError
from .herdr import Runner
from .meta_repo import Git, Run, default_run
from .names import FLEET_SYNONYMS
from .paths import user_home
from .setup_agents import (Which, captain_workers, check_agent_clis, check_daemon, check_envoy, check_herdr,
                           check_names)
from .setup_config import check_config
from .setup_files import check_homes, check_inboxes, check_meta, check_work_root
from .setup_layout import find_work_root, layout_for
from .setup_records import check_decision_log, check_task_board, check_work_log
from .setup_report import Report
from .setup_skills import check_skills_sync

EXIT_STEPS = 3
AREAS = ("herdr", "agent-clis", "names", "config", "work-root", "agent-homes", "inboxes", "task-board",
         "decision-log", "work-log", "daemon", "skills-sync", "meta", "envoy")


@dataclass
class Io:
    """Process inputs and outputs, injected so tests run offline."""

    env: Mapping[str, str]
    cwd: Path
    herdr_run: Runner
    which: Which
    unit_run: units.Runner
    system: str
    out: TextIO
    err: TextIO
    git_run: Run = default_run
    skills_checkout: Path | None = None


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the fleet_setup_check.py parser."""
    parser = cli_tolerance.TolerantParser(
        input_example='fleet: "alpha"\n', prog="fleet_setup_check.py",
        description="Report what is present, missing, or wrong in the fleet setup.",
        synonyms={**FLEET_SYNONYMS, "--fleet-config": "--config", "--dryrun": "--dry-run"})
    parser.add_argument("--config", help="Fleet configuration file (default: $AGENT_FLEET_CONFIG, else found)")
    parser.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    parser.add_argument("--dry-run", action="store_true", help="Create nothing; report each safe fix as would-create")
    cli_tolerance.output.add_output_switches(parser)
    return parser


def _named_config(flag: str | None, io: Io) -> Path | None:
    """Return the file --config or AGENT_FLEET_CONFIG names; one that does not exist is a FleetError."""
    named = flag or io.env.get("AGENT_FLEET_CONFIG")
    if not named:
        return None
    path = Path(named).expanduser()
    if not path.is_file():
        raise FleetError(f"fleet configuration {path} does not exist")
    return path.resolve()


def run(args: object, io: Io) -> int:
    """Run every area, print the report, and return 0 when clean, else 3."""
    work_root = find_work_root(io.env, io.cwd)
    if work_root is None:
        raise FleetError(f"no work root: AGENT_WORK_ROOT is not set and no agents/ folder found above {io.cwd}")
    report = Report()
    settings = check_config(io.env, work_root, named=_named_config(args.config, io), fleet=args.fleet,
                            report=report, err=io.err, dry_run=args.dry_run)
    workers, worker_labels = captain_workers(io.env, settings.fleet, work_root)
    check_herdr(io.herdr_run, io.which, settings, report, env=io.env, dry_run=args.dry_run,
                workers=workers, worker_labels=worker_labels)
    check_agent_clis(io.which, settings, report)
    check_names(settings, report)
    captain_names.check_setup(io.env, settings.fleet, work_root, settings.agents, report)
    layout = layout_for(work_root, settings.paths)
    check_inboxes(layout, settings, args.dry_run, report)
    layout = layout_for(work_root, settings.paths)
    check_work_root(layout, report, args.dry_run)
    check_homes(layout, settings, report)
    check_task_board(layout, report, settings.standalone)
    check_decision_log(layout, io.env, report)
    check_work_log(layout, report)
    check_daemon(io.system, io.unit_run, settings.fleet, report, settings.standalone,
                 declined=settings.setup.get("fleet_monitor") == "declined")
    budget_watch_setup.check(io.system, io.unit_run, settings.fleet, env=io.env, home=user_home(io.env),
                             report=report)
    if io.skills_checkout is not None:
        check_skills_sync(settings.setup, io.skills_checkout, io.system, io.env, report,
                          standalone=settings.standalone)
    check_meta(layout, settings, report, Git(io.git_run))
    check_envoy(settings, report)
    report.items.sort(key=lambda entry: AREAS.index(entry["area"]))
    text = report.write({"fleet": settings.fleet, "work_root": str(work_root)}, args.all)
    cli_tolerance.output.emit(text, io.out, io.err, "fleet_setup_check.py", io.env)
    return EXIT_STEPS if report.has_findings() else 0


def main(argv: list[str], io: Io) -> int:
    """Parse the command line and run the check; a check failure prints one Error: line."""
    args = cli_tolerance.parse(build_parser(), argv)
    if args.fleet is None and io.env.get("FLEET_MONITOR_FLEET"):
        args.fleet = io.env["FLEET_MONITOR_FLEET"]
        cli_tolerance.note_default(io.err, "--fleet", args.fleet)
    try:
        return run(args, io)
    except cli_tolerance.ToolError as error:
        print(f"Error: {error}", file=io.err)
        return getattr(error, "exit_code", EXIT_ERROR) or EXIT_ERROR
