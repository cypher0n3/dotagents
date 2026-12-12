"""leader-wake-policy: the one validating writer for the policy and the hang watch list (Q8, R-FLEET-034)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from .errors import FleetError
from .names import require_fleet, require_name
from .paths import config_dir
from .policy import PolicyStore, backups_keep, get_key, parse_value, policy_errors, render_wake_sample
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="leader_wake_policy.py", description="Read and change the leader-wake "
                                     "policy and hang watch list for one fleet.")
    parser.add_argument("--fleet", help="Fleet name (default: $LEADER_WAKE_FLEET)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="Print the policy")
    get = sub.add_parser("get", help="Print one dotted key")
    get.add_argument("key")
    setter = sub.add_parser("set", help="Set one dotted key; arrays take comma-separated values")
    setter.add_argument("key")
    value = setter.add_mutually_exclusive_group(required=True)
    value.add_argument("value", nargs="?")
    value.add_argument("--file", type=Path, help="Read a multi-line string value from a file")
    sub.add_parser("prompt", help="Print a sample wake file built from the prompt templates")
    sub.add_parser("check", help="Validate the policy and the hang watch list")
    watch = sub.add_parser("watch", help="Show or edit the hang watch list")
    actions = watch.add_subparsers(dest="watch_command", required=True)
    for action in ("add", "remove"):
        edit = actions.add_parser(action, help=f"{action.capitalize()} one agent under one lead")
        edit.add_argument("lead")
        edit.add_argument("name", help="An agent name, or pane:<pane id> for a seat herdr shows without a name")
    actions.add_parser("show", help="Print the hang watch list")
    return parser


def _set(store: PolicyStore, args: argparse.Namespace) -> str:
    if args.file is not None:
        try:
            value: object = args.file.read_text(encoding="utf-8")
        except OSError as error:
            raise FleetError(f"cannot read {args.file}: {error.strerror}") from error
    else:
        value = parse_value(args.key, args.value)
    store.update(args.key, value)
    return f"set {args.key} in {store.policy_path}\n"


def _check(store: PolicyStore) -> str:
    errors = policy_errors(store.load())
    if errors:
        raise FleetError(f"invalid policy {store.policy_path}: " + "; ".join(errors))
    load_watch(store.hang_watch_path())
    return f"policy OK: {store.policy_path}\n"


def _watch(store: PolicyStore, args: argparse.Namespace, now: datetime) -> str:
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


def run(args: argparse.Namespace, store: PolicyStore, now: datetime) -> str:
    """Run one command and return what it prints."""
    if args.command == "show":
        return dump_yaml(store.load())
    if args.command == "get":
        value = plain(get_key(plain(store.load()), args.key))
        return dump_yaml(value) if isinstance(value, (dict, list)) else f"{value}\n"
    if args.command == "set":
        return _set(store, args)
    if args.command == "prompt":
        return render_wake_sample(store.load_valid())
    if args.command == "check":
        return _check(store)
    return _watch(store, args, now)


def main(argv: list[str], io: Io) -> int:
    """Run the command; print `Error:` and return 1 on any failure."""
    args = build_parser().parse_args(argv)
    try:
        fleet = require_fleet(args.fleet, io.env)
        io.out.write(run(args, PolicyStore(config_dir(io.env, io.home, fleet)), io.now()))
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    return 0
