"""Budget commands (Fleet Budget: Tool and Files, Writing Records, Check-In, Window Objects, Cost Hints)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import budget, budget_arguments, budget_checkin, budget_context, budget_records, budget_watch, budget_write
from . import cli_tolerance, eventlog, grant_cli
from .errors import FleetError
from .herdr import Herdr, Runner, subprocess_runner
from .names import default_fleet, require_fleet
from .tools import FLEET_BUDGET
from .yamlio import atomic_write, dump_file, dump_yaml


@dataclass
class Io:
    """Inject the clock, environment and herdr boundary for offline command tests."""

    env: Mapping[str, str]
    home: Path
    now: Callable[[], datetime]
    out: TextIO
    err: TextIO
    herdr_run: Runner = subprocess_runner


def _pool(policy: dict, name: str) -> dict:
    for pool in budget.pools(policy):
        if pool["name"] == name:
            return pool
    candidates = ", ".join(pool["name"] for pool in budget.pools(policy))
    raise cli_tolerance.UsageError(f"argument pool: invalid pool {name!r}; candidates: {candidates}")


def _store(io: Io) -> budget_records.Store:
    return budget_records.Store(budget_records.state_directory(io.env, io.home) / "budget-records.yaml", io.err)


def _list_records(args: argparse.Namespace, io: Io, _context: budget_context.Context) -> int:
    store = _store(io)
    records = store.load()
    now = io.now().replace(microsecond=0)
    cli_tolerance.arguments_checked()
    shown = records if args.all else budget_records.active(records, now)
    document = {"records": cli_tolerance.output.cap(shown, args.all, str(store.path))}
    line = cli_tolerance.output.summary(f"{len(shown)} records listed" if shown else "no records match")
    cli_tolerance.output.emit(f"{dump_yaml(document)}{line}\n", io.out, io.err, "fleet_budget.py", io.env)
    return 0


def _add_record(args: argparse.Namespace, io: Io, context: budget_context.Context) -> int:
    now = io.now().replace(microsecond=0)
    store = _store(io)
    pool = _pool(context.policy, args.pool)
    caller = grant_cli.guard(context.policy, args.pool, io.env, Herdr(io.herdr_run), io.home, kind=args.kind)
    entries = budget_context.entries(context.log)
    record = budget_write.build(args, pool, caller, now, notes=io.err, entries=entries, policy=context.policy)
    warn = budget_write.warn_record(args, record) if args.warn is not None else None
    if warn:
        budget_write.validate_record(warn, pool)
    if args.quartermaster_call:
        budget_write.check_call(record, store.load(), context.policy, pool, now, entries=entries)
    cli_tolerance.arguments_checked()
    saved = store.add(record, now, check=(
        lambda rows: budget_write.check_call(record, rows, context.policy, pool, now, entries=entries)
        if args.quartermaster_call else None))
    if "supersedes" in saved:
        cli_tolerance.note_fix(io.err, f"superseded {saved['supersedes']}")
    text = (f"BUDGET-ADD {saved['id']} {saved['kind']} {saved['pool']} "
            f"{saved.get('value', 'none')} by {caller['name']}")
    _written(saved, text, context, now, io)
    if warn:
        saved = store.add(warn, now)
        _written(saved, f"BUDGET-ADD {saved['id']} warn {saved['pool']} {saved['value']} by {caller['name']}",
                 context, now, io)
    return 0


def _end_record(args: argparse.Namespace, io: Io, context: budget_context.Context) -> int:
    now = io.now().replace(microsecond=0)
    store = _store(io)
    matches = [row for row in budget_records.active(store.load(), now) if
               (row["pool"] == args.id and row["kind"] == args.kind if args.kind else row["id"] == args.id)]
    if len(matches) != 1:
        raise FleetError(f"end requires one active record; matching ids: "
                         f"{', '.join(row['id'] for row in matches) or 'none'}")
    prior = matches[0]
    caller = grant_cli.guard(context.policy, prior["pool"], io.env, Herdr(io.herdr_run), io.home,
                             kind=prior["kind"])
    cli_tolerance.arguments_checked()
    saved = store.end(prior["id"], now, caller)
    _written(saved, f"BUDGET-END {prior['id']} by {caller['name']}", context, now, io)
    return 0


def _written(record: dict, text: str, context: budget_context.Context, now: datetime, io: Io) -> None:
    eventlog.append(context.log, text, now.timestamp(), eventlog.limits(context.policy))
    io.out.write(dump_yaml(record))


def _check_in(_args: argparse.Namespace, io: Io, context: budget_context.Context) -> int:
    now = io.now().replace(microsecond=0)
    records = _store(io).load()
    cli_tolerance.arguments_checked()
    directory = budget_records.state_directory(io.env, io.home)
    watch = budget_checkin.load_watch(directory / "budget-watch.yaml", io.err)
    result = budget_checkin.check_in(
        context.policy, records, budget_context.entries(context.log), now, fleet=context.fleet, watch=watch)
    atomic_write(budget_records.state_directory(io.env, io.home) / "pace.yaml", dump_file(result, FLEET_BUDGET))
    io.out.write(dump_yaml(result))
    return 3 if any(pool["status"] != "ok" for pool in result["pools"]) else 0


def _window(args: argparse.Namespace, io: Io, context: budget_context.Context) -> int:
    pool = _pool(context.policy, args.pool)
    cli_tolerance.arguments_checked()
    result = budget_checkin.pool_result(pool, _store(io).load(), budget_context.entries(context.log),
                                        context.policy, io.now(), fleet=context.fleet)
    io.out.write(dump_yaml({"pool": args.pool, **(result["window"] or {
        "status": result["status"], "reason": result["reason"]})}))
    return 0


def _hints(args: argparse.Namespace, io: Io, context: budget_context.Context) -> int:
    pool = _pool(context.policy, args.pool)
    cli_tolerance.arguments_checked()
    result = budget_checkin.hints(pool, _store(io).load(), budget_context.entries(context.log), io.now())
    io.out.write(dump_yaml(result))
    return 0


HANDLERS = {"add": _add_record, "end": _end_record, "list": _list_records,
            "check-in": _check_in, "window": _window, "hints": _hints, "watch": budget_watch.run}


def main(argv: list[str], io: Io) -> int:
    """Exit 0 for success and 1 for policy, arguments, store or caller errors."""
    parser = budget_arguments.build_parser(HANDLERS)
    try:
        with redirect_stdout(io.out):
            args = cli_tolerance.parse(parser, argv)
    except SystemExit as stop:
        raise SystemExit(1 if stop.code == 2 else stop.code) from stop
    default_fleet(parser, args, io.env, io.err, 1)
    try:
        fleet = require_fleet(args.fleet, io.env)
        return args.handler(args, io, budget_context.resolve(fleet, io.env, io.home))
    except cli_tolerance.UsageError as error:
        return cli_tolerance.report_tool_error(parser, error)
    except (FleetError, cli_tolerance.ToolError, OSError) as error:
        print(f"Error: {error}", file=io.err)
        return 1


def entry(argv: list[str], io: Io) -> int:
    """Run tolerant document input with the budget command's argument-error exit code."""
    code = cli_tolerance.run_with_input(lambda words: main(words, io), argv)
    return 1 if code == 2 else code
