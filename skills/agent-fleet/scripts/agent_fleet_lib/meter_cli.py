"""meter-read and fleet-monitor-policy notional-gate: the process edges around the meter and the gate.

Spec: Meter Reader and Notional Work Gate.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from . import backends, board, budget, cli_tolerance, eventlog, meter
from .errors import EXIT_ERROR, FleetError
from .grants import is_word
from .names import FLEET_SYNONYMS, default_fleet, require_fleet
from .notional_gate import Facts, GateIo, decide
from .paths import find_config_dir, state_dir
from .policy import PolicyStore, board_path
from .workroot import resolve_config
from .yamlio import dump_yaml

EXIT_DENIED = 3


@dataclass
class Io:
    """Process edges, injected for tests."""

    env: Mapping[str, str]
    home: Path
    cwd: Path
    now: Callable[[], datetime]
    out: TextIO
    err: TextIO


@dataclass
class Fleet:
    """One fleet's validated policy, event log, and backend registry path."""

    policy: dict
    log: Path
    registry_path: Path


INPUT_EXAMPLE = """fleet: "alpha"
pool: "local"
"""


def load_fleet(name: str | None, io: Io, *, policy: dict | None = None) -> Fleet:
    """Return the fleet's validated policy, event log path, and backend registry path."""
    fleet = require_fleet(name, io.env)
    directory = find_config_dir(io.env, io.home, fleet)
    loaded = PolicyStore(directory).load_valid() if policy is None else policy
    return Fleet(loaded, state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG,
                 backends.registry_path(loaded, io.env, io.home))


def log_entries(log: Path) -> list[str]:
    """Return the event log lines; a missing log has none."""
    return eventlog.entries(log.read_text(encoding="utf-8")) if log.is_file() else []


def log_started(log: Path) -> datetime | None:
    """Return the first line's stamp when the log has been rotated, else None."""
    if not any(log.parent.glob(f"{log.name}.bak-*-rotate")):
        return None
    first = log_entries(log)[:1]
    try:
        return meter.parse_stamp(first[0].split(" ", 1)[0]) if first else None
    except ValueError:
        return None


def appender(fleet: Fleet, now: Callable[[], datetime]) -> Callable[[str], None]:
    """Return a function that appends one event through the event log writer."""
    return lambda text: eventlog.append(fleet.log, text, now().timestamp(), eventlog.limits(fleet.policy))


def read_pool(pool: dict, now: Callable[[], datetime]) -> meter.Reading:
    """Run the pool's meter; read_at comes from the clock before the line is written."""
    command, timeout, _ = budget.meter_settings(pool)
    return meter.read(command, timeout, now().astimezone(timezone.utc).replace(microsecond=0))


def meter_main(argv: list[str], io: Io) -> int:
    """meter-read --fleet <name> <pool>: exit 0 for ok, 3 for unreadable, 1 for a bad fleet, pool, or policy."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="meter_reader.py", description="Read one budget pool's meter.",
                                          synonyms=FLEET_SYNONYMS, checks_after_parse=True)
    parser.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    parser.add_argument("pool")
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    cli_tolerance.arguments_checked()
    try:
        fleet = load_fleet(args.fleet, io)
        pool = budget.find_pool(fleet.policy, args.pool)
        reading = read_pool(pool, io.now)
        if meter.should_record(log_entries(fleet.log), args.pool, reading, decided=False):
            appender(fleet, io.now)(meter.meter_text(args.pool, reading))
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    io.out.write(meter.meter_text(args.pool, reading) + "\n")
    return 0 if reading.ok else EXIT_DENIED


def gate_io(fleet: Fleet, io: Io) -> GateIo:
    """Wire the gate to the fleet's event log, board, and meters."""
    config = resolve_config(io.env, io.cwd)
    now = io.now().astimezone(timezone.utc)
    return GateIo(policy=fleet.policy, now=now, local_time=io.now().astimezone().time(),
                  entries=lambda: log_entries(fleet.log), log_started=lambda: log_started(fleet.log),
                  read_meter=lambda pool: read_pool(pool, io.now), append=appender(fleet, io.now),
                  tasks=lambda: board.load_board(board_path(fleet.policy, config)), env=io.env,
                  registry_path=fleet.registry_path)


def gate_word_error(args: argparse.Namespace) -> str | None:
    """Return the usage error for a notional-gate value that is not one word of printable characters, or None."""
    for label, value in (("seat name", args.seat), ("--kind", args.kind), ("--model", args.model),
                         ("--effort", args.effort)):
        if not is_word(value or ""):
            return f"{label} must be one word of printable characters"
    return None


def gate_main(args: argparse.Namespace, io: Io, *, policy: dict | None = None) -> int:
    """notional-gate: print allowed and reason as YAML; exit 0 when allowed, 3 when not."""
    facts = Facts(seat=args.seat, kind=args.kind, model=args.model, effort=args.effort, pool=args.pool)
    decision = decide(gate_io(load_fleet(args.fleet, io, policy=policy), io), facts)
    result = {"allowed": decision.allowed, "reason": decision.reason}
    if decision.grant_command is not None:
        result["grant_command"] = decision.grant_command
    io.out.write(dump_yaml(result))
    return 0 if decision.allowed else EXIT_DENIED
