"""meter-read and fleet-monitor-policy notional-gate: the process edges around the meter and the gate.

Spec: Agent Fleet, Meter Reader and Notional Work Gate; Fleet Budget, Tool and Files.
"""

from __future__ import annotations

import argparse
import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from . import backends, board, budget, budget_context, budget_records, cli_tolerance, eventlog, meter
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
    herdr_run: Callable[[list[str]], str] | None = None


@dataclass
class Fleet:
    """One fleet's validated policy, event log, and backend registry path."""

    policy: dict
    log: Path
    registry_path: Path
    budget_policy: dict | None
    fleet: str


INPUT_EXAMPLE = """fleet: "alpha"
pool: "local"
"""


def load_fleet(name: str | None, io: Io, *, policy: dict | None = None, resource: bool = True) -> Fleet:
    """Return the fleet's validated policy, event log path, and backend registry path."""
    fleet = require_fleet(name, io.env, io.cwd)
    directory = find_config_dir(io.env, io.home, fleet)
    loaded = PolicyStore(directory).load_valid() if policy is None else policy
    if not resource:
        return Fleet(loaded, state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG,
                     backends.registry_path(loaded, io.env, io.home), None, fleet)
    resource = budget_context.resolve(fleet, io.env, io.home)
    combined = copy.deepcopy(loaded)
    combined["budget"] = copy.deepcopy(resource.policy["budget"])
    combined["budget"]["pools"] = resource.pools
    return Fleet(combined, resource.log, backends.registry_path(loaded, io.env, io.home), resource.policy, fleet)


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
    limits = eventlog.limits(fleet.budget_policy or fleet.policy)
    return lambda text: eventlog.append(fleet.log, text, now().timestamp(), limits)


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
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR, cwd=io.cwd)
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
    now = io.now().astimezone(timezone.utc)
    records = budget_records.Store(budget_records.state_directory(io.env, io.home) / "budget-records.yaml",
                                   io.err).load() if fleet.budget_policy is not None else []
    return GateIo(records=records, fleet=fleet.fleet, policy=fleet.policy, now=now,
                  local_time=io.now().astimezone().time(),
                  entries=lambda: log_entries(fleet.log), log_started=lambda: log_started(fleet.log),
                  read_meter=lambda pool: read_pool(pool, io.now), append=appender(fleet, io.now),
                  tasks=lambda: board.load_board(board_path(fleet.policy, resolve_config(io.env, io.cwd))), env=io.env,
                  registry_path=fleet.registry_path, herdr_run=io.herdr_run,
                  warn=lambda text: print(f"Warning: {text}", file=io.err),
                  resource=(lambda: gate_io(load_fleet(fleet.fleet, io), io))
                  if fleet.budget_policy is None else None)


def gate_word_error(args: argparse.Namespace) -> str | None:
    """Return the usage error for a notional-gate value that is not one word of printable characters, or None."""
    for label, value in (("seat name", args.seat), ("--kind", args.kind), ("--model", args.model),
                         ("--effort", args.effort)):
        if not is_word(value or ""):
            return f"{label} must be one word of printable characters"
    return None


def gate_main(args: argparse.Namespace, io: Io, *, policy: dict | None = None) -> int:
    """notional-gate: print allowed and reason as YAML; exit 0 when allowed, 3 when not."""
    fleet = require_fleet(args.fleet, io.env, io.cwd)
    io = replace(io, env={**io.env, "FLEET_MONITOR_FLEET": fleet})
    facts = Facts(seat=args.seat, kind=args.kind, model=args.model, effort=args.effort, pool=args.pool)
    decision = decide(gate_io(load_fleet(args.fleet, io, policy=policy, resource=False), io), facts)
    result = {"allowed": decision.allowed, "reason": decision.reason, "cost_hint": decision.cost_hint}
    if decision.grant_command is not None:
        result["grant_command"] = decision.grant_command
    io.out.write(dump_yaml(result))
    return 0 if decision.allowed else EXIT_DENIED
