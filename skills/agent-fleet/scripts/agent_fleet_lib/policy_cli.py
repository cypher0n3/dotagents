"""fleet-monitor-policy: the one validating writer for the policy and the hang watch list (R-FLEET-034)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from io import StringIO
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, quartermaster_role, eventlog, file_repair, grant_cli, meter_cli, repair_kinds
from .errors import EXIT_ERROR, FleetError
from .herdr import Herdr, Runner, caller_pane, subprocess_runner
from .names import FLEET_SYNONYMS, default_fleet, require_fleet, require_name
from .paths import config_dir, state_dir
from .policy import (PolicyStore, get_key, ignored_settings, parse_value, render_wake_sample, with_defaults,
                     require_valid, set_key, unset_key)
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


INPUT_EXAMPLE = """watch:
  add:
    fleet: "alpha"
    captain: "Captain"
    name: "Coder"
"""


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the fleet-monitor-policy parser with every subcommand."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="fleet_monitor_policy.py", synonyms=FLEET_SYNONYMS,
                                          checks_after_parse=True,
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
    unsetter = sub.add_parser("unset", help="Remove one or more dotted keys, sections, or list items, such as "
                                            "captains.1, in one validated write")
    unsetter.add_argument("keys", nargs="+", metavar="KEY")
    sub.add_parser("prompt", help="Print a sample wake file built from the prompt templates")
    sub.add_parser("check", help="Validate the policy and the hang watch list")
    watch = sub.add_parser("watch", help="Show or edit the hang watch list")
    actions = watch.add_subparsers(dest="watch_command", required=True)
    for action in ("add", "remove"):
        edit = actions.add_parser(action, help=f"{action.capitalize()} one agent under one captain")
        # The legacy destination remains a document input alias; help uses the canonical metavar.
        edit.add_argument("lead", metavar="captain")
        edit.add_argument("name", help="An agent name, or pane:<pane id> for a seat herdr shows without a name")
    actions.add_parser("show", help="Print the hang watch list")
    gate = sub.add_parser("notional-gate", synonyms={"--reasoning-effort": "--effort", "--budget-pool": "--pool"},
                          help="Ask whether a notional seat may open; exit 0 allowed, 3 denied")
    gate.add_argument("seat", help="The seat's herdr name")
    gate.add_argument("--kind", required=True)
    gate.add_argument("--model", required=True)
    gate.add_argument("--effort", required=True)
    gate.add_argument("--pool", help="The budget pool a cloud seat draws on")
    grant_cli.add_arguments(sub.add_parser("grant", help="List, add, or remove budget grants"))
    return parser


def _is_operator_only_key(key: str) -> bool:
    """Return whether key is an operator-only budget setting (R-FLEET-051, R-FLEET-146)."""
    parts = key.split(".")
    if len(parts) >= 2 and parts[:2] == ["budget", "quiet_hours"]:
        return True
    if len(parts) >= 4 and parts[:2] == ["budget", "pools"] and parts[3] in ("allowance", "money"):
        return True
    return False


def _refuse_operator_key(key: str, env: Mapping[str, str]) -> None:
    """Refuse an operator-only budget key from inside a herdr pane."""
    if caller_pane(env) and _is_operator_only_key(key):
        raise FleetError(f"{key} is an operator-only setting and cannot be changed from inside a herdr pane")


def _set(store: PolicyStore, args: argparse.Namespace, env: Mapping[str, str]) -> str:
    """Set every KEY VALUE pair in one validated write, so a bad pair leaves the policy unchanged."""
    if args.file is not None:
        _refuse_operator_key(args.assignments[0], env)
        return _set_file(store, args.assignments[0], args.file, env)
    pairs = []
    for key, raw in zip(args.assignments[0::2], args.assignments[1::2], strict=True):
        _refuse_grant_key(key)
        _refuse_operator_key(key, env)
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


def _unset(store: PolicyStore, keys: list[str], env: Mapping[str, str]) -> str:
    """Remove every key, in the order given, in one validated write; keys the policy does not hold change nothing."""
    for key in keys:
        _refuse_grant_key(key)
        _refuse_operator_key(key, env)
    probe = store.load() if store.exists() else {}
    held = [key for key in keys if unset_key(probe, key)]
    if held:
        store.edit(lambda policy: [unset_key(policy, key) for key in held])
    return "".join(f"unset {key} in {store.policy_path}\n" if key in held else
                   f"{key} is not set in {store.policy_path}\n" for key in keys)


def _check(store: PolicyStore, env: Mapping[str, str], home: Path) -> str:
    """Validate the policy and hang watch list and report quartermaster-role notes."""
    loaded = require_valid(store.load(), str(store.policy_path))
    load_watch(store.hang_watch_path())
    notes = quartermaster_role.check_notes(loaded, env, home) + ignored_settings(loaded)
    extra = "".join(f"{note}\n" for note in notes)
    return f"policy OK: {store.policy_path}\n{extra}"


def _watch(store: PolicyStore, args: argparse.Namespace, now: datetime, stream: TextIO) -> str:
    """Print the hang watch list, or add or remove one entry; an edit names only a captain the policy has."""
    path = store.hang_watch_path()
    if args.watch_command == "show":
        reader = partial(file_repair.load_repaired, kind=repair_kinds.WATCH, tool="fleet_monitor_policy",
                         stream=stream, dry_run=True)
        watch = load_watch(path, reader=reader)
    else:
        policy = store.load_valid() if store.exists() else None
        known = frozenset(captain["name"] for captain in policy["captains"]) if policy else None
        keep = (policy or with_defaults({}))["backups"]["keep"]
        watch = edit_watch(path, WatchEdit(args.watch_command, require_name("captain", args.lead.lower()),
                                           require_watch_entry(args.name), now, keep, known))
    return dump_yaml(watch) if watch else "{}\n"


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
    """Report set usage errors and a notional-gate word error as usage errors, keeping exit code 1."""
    _set_usage(parser, args)
    word_error = meter_cli.gate_word_error(args) if args.command == "notional-gate" else None
    if word_error:
        parser.error(word_error, EXIT_ERROR)


def _writes_policy(args: argparse.Namespace) -> bool:
    """Return whether the command explicitly changes policy.yaml."""
    return args.command in ("set", "unset") or (args.command == "grant" and args.grant_command != "list")


def _writes_watch(args: argparse.Namespace) -> bool:
    """Return whether the command explicitly changes the hang watch list."""
    return args.command == "watch" and args.watch_command != "show"


def _repair(store: PolicyStore, args: argparse.Namespace, err: TextIO) -> None:
    """Repair only a file the command explicitly requests to change."""
    if _writes_policy(args) and store.exists():
        file_repair.load_repaired(store.policy_path, repair_kinds.POLICY, "fleet_monitor_policy", err)
    if _writes_watch(args) and store.hang_watch_path().is_file():
        file_repair.load_repaired(store.hang_watch_path(), repair_kinds.WATCH, "fleet_monitor_policy", err)


def _policy_store(args: argparse.Namespace, edges: Io, fleet: str) -> PolicyStore:
    """Resolve a read-only policy view, adopting a fleet folder only for an explicit mutation."""
    if _writes_policy(args):
        return PolicyStore(config_dir(edges.env, edges.home, fleet, adopt=True))
    directory = config_dir(edges.env, edges.home, fleet, adopt=_writes_watch(args))
    reader = partial(file_repair.load_repaired, kind=repair_kinds.POLICY, tool="fleet_monitor_policy",
                     stream=edges.err, dry_run=True)
    return PolicyStore(directory, reader=reader)


def _grant(parser: cli_tolerance.TolerantParser, args: argparse.Namespace, store: PolicyStore, io: Io,
           log: Path) -> str:
    """Run a grant command; a grant add's argument errors are usage errors keeping exit code 1."""
    now = io.now()
    if args.grant_command == "add":
        error = grant_cli.add_error(store.load_valid(), args, now)
        if error:
            parser.error(error, EXIT_ERROR)
    herdr = Herdr(io.herdr_run)
    return grant_cli.run(args, store, now,
                         lambda policy, pool: grant_cli.guard(policy, pool, io.env, herdr, io.home), log)


def run(args: argparse.Namespace, store: PolicyStore, now: datetime, env: Mapping[str, str],
        home: Path | None = None, *, err: TextIO | None = None) -> str:
    """Run one command and return what it prints."""
    if args.command == "show":
        return dump_yaml(store.load())
    if args.command == "get":
        value = plain(get_key(plain(store.load()), args.key))
        return dump_yaml(value) if isinstance(value, (dict, list)) else f"{value}\n"
    if args.command == "set":
        return _set(store, args, env)
    if args.command == "unset":
        return _unset(store, args.keys, env)
    if args.command == "prompt":
        return render_wake_sample(store.load_valid())
    if args.command == "check":
        return _check(store, env, home or Path.home())
    return _watch(store, args, now, err or StringIO())


def main(argv: list[str], io: Io) -> int:
    """Run the command; print `Error:` and return 1 on any failure."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    _check_arguments(parser, args)
    cli_tolerance.arguments_checked()
    try:
        fleet = require_fleet(args.fleet, io.env)
        store = _policy_store(args, io, fleet)
        _repair(store, args, io.err)
        if args.command == "notional-gate":
            return meter_cli.gate_main(args, meter_cli.Io(env=io.env, home=io.home, cwd=io.cwd, now=io.now,
                                                          out=io.out, err=io.err), policy=store.load_valid())
        if args.command == "grant":
            io.out.write(_grant(parser, args, store, io, state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG))
        else:
            io.out.write(run(args, store, io.now(), io.env, io.home, err=io.err))
    except (FleetError, file_repair.RepairError) as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR if isinstance(error, file_repair.RepairError) else error.exit_code
    return 0
