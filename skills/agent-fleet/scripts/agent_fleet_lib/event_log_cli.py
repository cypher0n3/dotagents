"""event-log append: the one writer of a fleet's coordinator event log."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, eventlog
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


def main(argv: list[str], io: Io) -> int:
    """Append one event line to the fleet's event log under $XDG_STATE_HOME/leader-wake/<fleet>/."""
    parser = cli_tolerance.TolerantParser(prog="event_log.py", description="Write the coordinator event log.",
                                          synonyms=FLEET_SYNONYMS)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("append", help="Append one event: the decision and why, on one line")
    add.add_argument("--fleet", help="Fleet name (default: $LEADER_WAKE_FLEET)")
    add.add_argument("text")
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    now = io.now()
    try:
        fleet = require_fleet(args.fleet, io.env)
        store = PolicyStore(config_dir(io.env, io.home, fleet))
        policy = store.load_valid() if store.policy_path.is_file() else None
        line = eventlog.append(state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG, args.text, now,
                               eventlog.limits(policy))
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    print(line[2:], file=io.out)
    return 0
