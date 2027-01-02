"""event-log append: the one writer of a fleet's quartermaster event log."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, eventlog, file_repair, repair_kinds
from .errors import EXIT_ERROR, FleetError
from .names import FLEET_SYNONYMS, default_fleet, require_fleet
from .paths import config_dir, state_dir
from .policy import PolicyStore


@dataclass
class Io:
    """Process edges, injected for tests."""

    env: Mapping[str, str]
    home: Path
    now: Callable[[], float]
    out: TextIO
    err: TextIO


INPUT_EXAMPLE = """append:
  fleet: "alpha"
  text: "Build checks passed."
"""


def main(argv: list[str], io: Io) -> int:
    """Append one event line to the fleet's event log under $XDG_STATE_HOME/fleet-monitor/<fleet>/."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="event_log.py", description="Write the quartermaster event log.",
                                          synonyms=FLEET_SYNONYMS, checks_after_parse=True)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("append", help="Append one event: the decision and why, on one line")
    add.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    add.add_argument("text")
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    cli_tolerance.arguments_checked()
    given = cli_tolerance.read_escaped_breaks("TEXT", args.text, io.err)
    try:
        given = cli_tolerance.clean_text(given, io.err, "TEXT")
    except ValueError as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    text = cli_tolerance.fold_breaks(given)
    if text != given:
        cli_tolerance.note_fix(io.err, 'folded line breaks in TEXT into " / "')
    now = io.now()
    try:
        fleet = require_fleet(args.fleet, io.env)
        store = PolicyStore(config_dir(io.env, io.home, fleet, adopt=True))
        policy = store.load_valid() if store.policy_path.is_file() else None
        log = state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG
        if log.is_file():
            file_repair.load_repaired(log, repair_kinds.EVENTS, "event_log", io.err)
        line = eventlog.append(log, text, now, eventlog.limits(policy))
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    except file_repair.RepairError as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    print(line[2:], file=io.out)
    return 0
