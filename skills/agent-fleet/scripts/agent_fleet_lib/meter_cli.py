"""meter-read and leader-wake-policy notional-gate: the process edges around the meter and the gate."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from . import board, budget, cli_tolerance, eventlog, meter, yaml_lite
from .errors import EXIT_ERROR, FleetError
from .names import FLEET_SYNONYMS, default_fleet, require_fleet
from .notional_gate import Facts, GateIo, decide
from .paths import DECISION_LOG, agents_root, config_dir, resolve_tool, state_dir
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
    """One fleet's validated policy and event log."""

    policy: dict
    log: Path


def load_fleet(name: str | None, io: Io) -> Fleet:
    """Return the fleet's validated policy and event log path."""
    fleet = require_fleet(name, io.env)
    policy = PolicyStore(config_dir(io.env, io.home, fleet)).load_valid()
    return Fleet(policy, state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG)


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
    parser = cli_tolerance.TolerantParser(prog="meter_reader.py", description="Read one budget pool's meter.",
                                          synonyms=FLEET_SYNONYMS)
    parser.add_argument("--fleet", help="Fleet name (default: $LEADER_WAKE_FLEET)")
    parser.add_argument("pool")
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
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


def _run(argv: list[str], env: Mapping[str, str]) -> str | None:
    try:
        result = subprocess.run(argv, env=dict(env), capture_output=True, text=True, check=False, timeout=30)
    except (subprocess.TimeoutExpired, OSError) as error:
        raise FleetError(f"decision log unreadable: {type(error).__name__}") from error
    return None if result.returncode else result.stdout


def _yaml(text: str | None) -> dict:
    try:
        data = yaml_lite.loads(text) if text else None
    except yaml_lite.YamlLiteError:
        return {}
    return data if isinstance(data, dict) else {}


def grant_cards(io: Io, work_root: Path, pool: str) -> list[tuple[object, object]]:
    """Return (card, log id) for each answered card the fleet decision log finds for the pool's grant prefix."""
    tool = [sys.executable, str(resolve_tool(agents_root(io.env, io.home), *DECISION_LOG))]
    env = {**{key: value for key, value in io.env.items() if key != "DECISION_LOG_FILE"},
           "AGENT_WORK_ROOT": str(work_root)}
    listing = _yaml(_run([*tool, "list", "--fleet", "--status", "answered", "--search", f"notional-grant:{pool}:"],
                         env))
    found = []
    for summary in listing.get("cards") or []:
        letter = summary.get("letter") if isinstance(summary, dict) else None
        if isinstance(letter, str) and letter.isalnum():
            shown = _yaml(_run([*tool, "show", "--fleet", letter], env))
            found.append((shown.get("card"), shown.get("log")))
    return found


def gate_io(fleet: Fleet, io: Io) -> GateIo:
    """Wire the gate to the fleet's event log, board, decision log, and meters."""
    config = resolve_config(io.env, io.cwd)
    work_root = config.require_work_root()
    now = io.now().astimezone(timezone.utc)
    return GateIo(policy=fleet.policy, now=now, local_time=io.now().astimezone().time(),
                  entries=lambda: log_entries(fleet.log), log_started=lambda: log_started(fleet.log),
                  cards=lambda pool: grant_cards(io, work_root, pool),
                  read_meter=lambda pool: read_pool(pool, io.now), append=appender(fleet, io.now),
                  tasks=lambda: board.load_board(board_path(fleet.policy, config)))


def gate_word_error(args: argparse.Namespace) -> str | None:
    """Return the usage error for a notional-gate value that is not one word of printable characters, or None."""
    for label, value in (("seat name", args.seat), ("--kind", args.kind), ("--model", args.model),
                         ("--effort", args.effort)):
        if not value or not value.isprintable() or any(char.isspace() for char in value):
            return f"{label} must be one word of printable characters"
    return None


def gate_main(args: argparse.Namespace, io: Io) -> int:
    """notional-gate: print allowed and reason as YAML; exit 0 when allowed, 3 when not."""
    facts = Facts(seat=args.seat, kind=args.kind, model=args.model, effort=args.effort, pool=args.pool)
    decision = decide(gate_io(load_fleet(args.fleet, io), io), facts)
    io.out.write(dump_yaml({"allowed": decision.allowed, "reason": decision.reason}))
    return 0 if decision.allowed else EXIT_DENIED
