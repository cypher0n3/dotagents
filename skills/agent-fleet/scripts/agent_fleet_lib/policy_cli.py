"""fleet-monitor-policy: the one validating writer for the policy and the hang watch list (R-FLEET-034)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import backends, cli_tolerance, eventlog, file_repair, grant_cli, meter_cli, repair_kinds
from .errors import EXIT_ERROR, FleetError
from .herdr import Herdr, Runner, subprocess_runner
from .names import FLEET_SYNONYMS, default_fleet, require_fleet, require_name
from .paths import config_dir, state_dir
from .policy import (PolicyStore, add_local, backups_keep, get_key, parse_value, remove_local, render_wake_sample,
                     require_valid, set_key)
from .watchlist import WatchEdit, edit_watch, load_watch, require_watch_entry
from .yamlio import dump_yaml, plain


@dataclass
class Io:
    """Process inputs and outputs, injected so tests run offline."""

    env: Mapping[str, str]
    home: Path
    now: Callable[[], datetime]
    out: TextIO
    err: TextIO
    cwd: Path = field(default_factory=Path.cwd)
    herdr_run: Runner = subprocess_runner


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the fleet-monitor-policy parser with every subcommand."""
    parser = cli_tolerance.TolerantParser(prog="fleet_monitor_policy.py", synonyms=FLEET_SYNONYMS,
                                          description="Read and change the fleet-monitor policy and hang watch list "
                                                      "for one fleet.")
    parser.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="Print the policy")
    get = sub.add_parser("get", help="Print one dotted key")
    get.add_argument("key")
    setter = sub.add_parser("set", synonyms={"--from-file": "--file"},
                            help="Set one or more dotted KEY VALUE pairs; arrays take comma-separated values")
    setter.add_argument("assignments", nargs="+", metavar="KEY")
    setter.add_argument("--file", type=Path, help="Read a multi-line string value for the one key")
    sub.add_parser("prompt", help="Print a sample wake file built from the prompt templates")
    sub.add_parser("check", help="Validate the policy and the hang watch list")
    watch = sub.add_parser("watch", help="Show or edit the hang watch list")
    actions = watch.add_subparsers(dest="watch_command", required=True)
    for action in ("add", "remove"):
        edit = actions.add_parser(action, help=f"{action.capitalize()} one agent under one lead")
        edit.add_argument("lead")
        edit.add_argument("name", help="An agent name, or pane:<pane id> for a seat herdr shows without a name")
    actions.add_parser("show", help="Print the hang watch list")
    local = sub.add_parser("local", help="List, add, or remove whole seats.local entries")
    local_actions = local.add_subparsers(dest="local_command", required=True)
    local_actions.add_parser("list", help="Print the seats.local entries with their indexes")
    add = local_actions.add_parser("add", synonyms={"--backend-name": "--backend", "--pattern": "--name-pattern"},
                                   help="Append one seats.local entry")
    add.add_argument("--backend", required=True, help="A backend name in the registry")
    match = add.add_mutually_exclusive_group(required=True)
    match.add_argument("--name-pattern", help="Shell-style pattern for the seat's herdr name")
    match.add_argument("--kind", help="Agent kind; needs --model")
    add.add_argument("--model", help="Model a seat of that kind runs; needs --kind")
    remove = local_actions.add_parser("remove", help="Remove the entry at an index")
    remove.add_argument("index", type=int)
    gate = sub.add_parser("notional-gate", synonyms={"--reasoning-effort": "--effort", "--budget-pool": "--pool"},
                          help="Ask whether a notional seat may open; exit 0 allowed, 3 denied")
    gate.add_argument("seat", help="The seat's herdr name")
    gate.add_argument("--kind", required=True)
    gate.add_argument("--model", required=True)
    gate.add_argument("--effort", required=True)
    gate.add_argument("--pool", help="The budget pool a cloud seat draws on")
    grant_cli.add_arguments(sub.add_parser("grant", help="List, add, or remove budget grants"))
    registry = sub.add_parser("backends", help="Show or check the backend registry")
    registry_actions = registry.add_subparsers(dest="backends_command", required=True)
    registry_actions.add_parser("show", help="Print the backend registry")
    registry_actions.add_parser("check", help="Validate the backend registry and the seats.local backend names")
    return parser


def _set(store: PolicyStore, args: argparse.Namespace, env: Mapping[str, str]) -> str:
    """Set every KEY VALUE pair in one validated write, so a bad pair leaves the policy unchanged."""
    if args.file is not None:
        return _set_file(store, args.assignments[0], args.file, env)
    pairs = []
    for key, raw in zip(args.assignments[0::2], args.assignments[1::2], strict=True):
        _refuse_grant_key(key)
        pairs.append((key, parse_value(key, raw)))
    store.edit(lambda policy: _apply_pairs(policy, pairs, env))
    return "".join(f"set {key} in {store.policy_path}\n" for key, _ in pairs)


def _set_file(store: PolicyStore, key: str, path: Path, env: Mapping[str, str]) -> str:
    """Set one key from a file, the same way a single KEY VALUE pair is set."""
    _refuse_grant_key(key)
    try:
        value: object = path.read_text(encoding="utf-8")
    except OSError as error:
        raise FleetError(f"cannot read {path}: {error.strerror}") from error
    store.update(key, value, env)
    return f"set {key} in {store.policy_path}\n"


def _refuse_grant_key(key: str) -> None:
    """Refuse a set of budget.grants, which only the guarded grant commands write."""
    if key == "budget.grants" or key.startswith("budget.grants."):
        raise FleetError("budget.grants is written only by: grant add and grant remove")


def _apply_pairs(policy: dict, pairs: list[tuple[str, object]], env: Mapping[str, str]) -> None:
    """Apply every pair to one policy copy; the caller validates and writes once."""
    for key, value in pairs:
        set_key(policy, key, value, env)


def _check(store: PolicyStore) -> str:
    """Validate the policy and the hang watch list; any problem raises FleetError."""
    require_valid(store.load(), str(store.policy_path))
    load_watch(store.hang_watch_path())
    return f"policy OK: {store.policy_path}\n"


def _watch(store: PolicyStore, args: argparse.Namespace, now: datetime) -> str:
    """Print the hang watch list, or add or remove one entry; an edit names only a lead the policy has."""
    path = store.hang_watch_path()
    if args.watch_command == "show":
        watch = load_watch(path)
    else:
        policy = store.load_valid() if store.exists() else None
        known = frozenset(lead["name"] for lead in policy["leads"]) if policy else None
        keep = backups_keep(policy)
        watch = edit_watch(path, WatchEdit(args.watch_command, require_name("lead", args.lead),
                                           require_watch_entry(args.name), now, keep, known))
    return dump_yaml(watch) if watch else "{}\n"


def _backends(store: PolicyStore, command: str) -> str:
    """Print the backend registry, or check it and the seats.local backend names against it."""
    policy = store.load_valid()
    path = backends.registry_path(policy, store.directory)
    registry = backends.load_registry(path)
    if command == "show":
        return dump_yaml({"backends": registry})
    backends.require_known_backends(policy, registry, path)
    return f"backend registry OK: {path}\n"


def _local_entry(args: argparse.Namespace) -> dict:
    """Return the seats.local entry local add describes."""
    if args.name_pattern is not None:
        return {"backend": args.backend, "name_pattern": args.name_pattern}
    return {"backend": args.backend, "kind": args.kind, "model": args.model}


def _local(store: PolicyStore, args: argparse.Namespace) -> str:
    """List, add, or remove whole seats.local entries."""
    if args.local_command == "list":
        entries = (store.load_valid().get("seats") or {}).get("local") or []
        return dump_yaml([{"index": index, **entry} for index, entry in enumerate(entries)]) if entries else "[]\n"
    if args.local_command == "add":
        entry = _local_entry(args)
        store.edit(lambda policy: add_local(policy, entry))
        return f"added seats.local entry for backend {args.backend} in {store.policy_path}\n"
    store.edit(lambda policy: remove_local(policy, args.index))
    return f"removed seats.local entry {args.index} in {store.policy_path}\n"


def _set_usage(parser: cli_tolerance.TolerantParser, args: argparse.Namespace) -> None:
    """Reject an odd assignment list, and --file combined with anything but one key."""
    if args.command != "set":
        return
    count = len(args.assignments)
    if args.file is not None and count != 1:
        parser.error("--file sets one key", EXIT_ERROR)
    if args.file is None and count % 2:
        parser.error("set takes KEY VALUE pairs", EXIT_ERROR)


def _check_arguments(parser: cli_tolerance.TolerantParser, args: argparse.Namespace) -> None:
    """Report the notional-gate word errors and the local add pairing errors as usage errors, keeping exit code 1."""
    _set_usage(parser, args)
    word_error = meter_cli.gate_word_error(args) if args.command == "notional-gate" else None
    if word_error:
        parser.error(word_error, EXIT_ERROR)
    if args.command != "local" or args.local_command != "add":
        return
    if args.name_pattern is not None and args.model is not None:
        parser.error("--model goes with --kind, not --name-pattern", EXIT_ERROR)
    if args.kind is not None and args.model is None:
        parser.error("the following arguments are required: --model", EXIT_ERROR)


def _repair(store: PolicyStore, args: argparse.Namespace, err: TextIO) -> None:
    """Repair the policy for every command that reads it, and the hang watch list for every watch command."""
    if store.exists():
        file_repair.load_repaired(store.policy_path, repair_kinds.POLICY, "fleet_monitor_policy", err)
    if args.command == "watch" and store.hang_watch_path().is_file():
        file_repair.load_repaired(store.hang_watch_path(), repair_kinds.WATCH, "fleet_monitor_policy", err)


def _grant(parser: cli_tolerance.TolerantParser, args: argparse.Namespace, store: PolicyStore, io: Io,
           log: Path) -> str:
    """Run a grant command; a grant add's argument errors are usage errors keeping exit code 1."""
    now = io.now()
    if args.grant_command == "add":
        error = grant_cli.add_error(store.load_valid(), args, now)
        if error:
            parser.error(error, EXIT_ERROR)
    herdr = Herdr(io.herdr_run)
    return grant_cli.run(args, store, now, lambda policy, pool: grant_cli.guard(policy, pool, io.env, herdr), log)


def run(args: argparse.Namespace, store: PolicyStore, now: datetime, env: Mapping[str, str]) -> str:
    """Run one command and return what it prints."""
    if args.command == "show":
        return dump_yaml(store.load())
    if args.command == "get":
        value = plain(get_key(plain(store.load()), args.key))
        return dump_yaml(value) if isinstance(value, (dict, list)) else f"{value}\n"
    if args.command == "set":
        return _set(store, args, env)
    if args.command == "prompt":
        return render_wake_sample(store.load_valid())
    if args.command == "check":
        return _check(store)
    if args.command == "local":
        return _local(store, args)
    if args.command == "backends":
        return _backends(store, args.backends_command)
    return _watch(store, args, now)


def main(argv: list[str], io: Io) -> int:
    """Run the command; print `Error:` and return 1 on any failure."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    _check_arguments(parser, args)
    try:
        fleet = require_fleet(args.fleet, io.env)
        store = PolicyStore(config_dir(io.env, io.home, fleet))
        _repair(store, args, io.err)
        if args.command == "notional-gate":
            return meter_cli.gate_main(args, meter_cli.Io(env=io.env, home=io.home, cwd=io.cwd, now=io.now,
                                                          out=io.out, err=io.err))
        if args.command == "grant":
            io.out.write(_grant(parser, args, store, io, state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG))
        else:
            io.out.write(run(args, store, io.now(), io.env))
    except (FleetError, file_repair.RepairError) as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR if isinstance(error, file_repair.RepairError) else error.exit_code
    return 0
