"""Policy and hang-list writer (Agent Fleet: Policy Tool; Fleet Budget: Meter Commands)."""

from __future__ import annotations

import argparse
import copy
import math
import os
import shlex
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from io import StringIO
from pathlib import Path
from typing import TextIO

from . import (armada_policy, budget, budget_context, captain_names, cli_tolerance, quartermaster_role, eventlog,
               file_repair, meter_cli, repair_kinds)
from .errors import EXIT_ERROR, FleetError
from .herdr import Herdr, Runner, caller_pane, subprocess_runner
from .names import FLEET_SYNONYMS, default_fleet, require_fleet, require_name
from .paths import config_dir
from .policy import (PolicyStore, get_key, ignored_settings, parse_value, render_wake_sample, with_defaults,
                     require_valid, set_key, unset_key)
from .watchlist import WatchEdit, edit_watch, load_watch, require_watch_entry
from .yamlio import dump_yaml, load_yaml, plain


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
    return parser


METER_ALLOWLIST = Path(__file__).resolve().parents[2] / "references" / "meter-allowlist.yaml"


def _commands(policy: dict) -> dict[str, list[str]]:
    """Snapshot meter argv by pool for an atomic policy change."""
    return {pool["name"]: list(pool["meter"]["command"]) for pool in budget.pools(policy) if "meter" in pool}


def _command_error(word: str) -> FleetError:
    return FleetError(f"the meter command {word} is not on the allowlist; the operator sets it")


def _allowed_command(command: list[str], policy: dict, env: Mapping[str, str]) -> list[str]:
    """Validate exact switches and typed values, resolving only the executable's base name on PATH."""
    readers = load_yaml(METER_ALLOWLIST)["readers"]
    name = Path(command[0]).name if command else "<empty>"
    if name not in readers:
        raise _command_error(name)
    executable = shutil.which(name, path=env.get("PATH", os.defpath))
    if executable is None:
        raise _command_error(name)
    switches = readers[name]["switches"]
    index = 1
    while index < len(command):
        switch = command[index]
        if switch not in switches:
            raise _command_error(switch)
        form = switches[switch]
        index += 1
        if form == "none":
            continue
        if index == len(command):
            raise _command_error(switch)
        value = command[index]
        if not _meter_value(value, form, policy):
            raise _command_error(value)
        index += 1
    return [executable, *command[1:]]


def _meter_value(value: str, form: str | list[str], policy: dict) -> bool:
    """Accept only a declared pool, finite number, or listed word."""
    if isinstance(form, list):
        return value in form
    if form == "pool":
        return value in _commands(policy)
    if form == "number":
        try:
            return math.isfinite(float(value))
        except ValueError:
            return False
    return False


def _meter_changes(policy: dict, old: dict[str, list[str]], edges: Io,
                   keys: tuple[str, ...] = ()) -> list[tuple[budget_context.Context, str]]:
    """Guard every changed meter, including new pools, before committing; return the audit events."""
    new = _commands(policy)
    written = set()
    for index, pool in enumerate(budget.pools(policy)):
        prefix = f"budget.pools.{index}.meter.command"
        if any(key == prefix or key.startswith(prefix + ".") for key in keys):
            written.add(pool["name"])
    changes = [(pool, new.get(pool, [])) for pool in dict.fromkeys([*old, *new])
               if old.get(pool) != new.get(pool) or pool in written]
    if not changes:
        return []
    context = budget_context.resolve(require_fleet(None, edges.env), edges.env, edges.home)
    holder = quartermaster_role.resolve_role_holder(context.policy, edges.env, edges.home)
    refusal = f"budget decisions belong to the admiral or configured quartermaster ({holder or 'the operator'})"
    caller = quartermaster_role.check_pane_caller(edges.env, Herdr(edges.herdr_run), holder, refusal)
    events = []
    for name, command in changes:
        if caller.role != "operator" and name in new:
            command = _allowed_command(command, policy, edges.env)
            budget.find_pool(policy, name)["meter"]["command"] = command

        def words(argv):
            return shlex.join([" ".join(word.split()) for word in argv])
        if old.get(name) != command:
            events.append((context, f"METER-COMMAND {name} by {caller.name} "
                                    f"{words(old.get(name, []))} -> {words(command)}"))
    return events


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


def _set(store: PolicyStore, args: argparse.Namespace, env: Mapping[str, str], edges: Io | None = None) -> str:
    """Set every KEY VALUE pair in one validated write, so a bad pair leaves the policy unchanged."""
    pairs = _assignment_pairs(args, env)
    audit = []

    def apply(policy: dict) -> None:
        old = _commands(policy)
        _apply_pairs(policy, pairs, env)
        require_valid(policy, "(not written)")
        if edges:
            audit.extend(_meter_changes(policy, old, edges, tuple(key for key, _ in pairs)))

    store.edit(apply)
    for context, text in audit:
        eventlog.append(context.log, text, edges.now().timestamp(), eventlog.limits(context.policy))
    return "".join(f"set {key} in {store.policy_path}\n" for key, _ in pairs)


def _assignment_pairs(args: argparse.Namespace, env: Mapping[str, str]) -> list[tuple[str, object]]:
    """Read file values and argument pairs through the same guarded write path."""
    keys = args.assignments[0::2]
    for key in keys:
        _refuse_grant_key(key)
        _refuse_operator_key(key, env)
    if args.file is not None:
        try:
            return [(keys[0], args.file.read_text(encoding="utf-8"))]
        except OSError as error:
            raise FleetError(f"cannot read {args.file}: {error.strerror}") from error
    return [(key, parse_value(key, raw)) for key, raw in
            zip(args.assignments[0::2], args.assignments[1::2], strict=True)]


def _refuse_grant_key(key: str) -> None:
    """Refuse a set of budget.grants, which grant records replace."""
    if key == "budget.grants" or key.startswith("budget.grants."):
        raise FleetError("budget.grants is retired; use fleet-budget add grant")


def _apply_pairs(policy: dict, pairs: list[tuple[str, object]], env: Mapping[str, str]) -> None:
    """Apply every pair to one policy copy; the caller validates and writes once."""
    for key, value in pairs:
        set_key(policy, key, value, env)


def _unset(store: PolicyStore, keys: list[str], env: Mapping[str, str], edges: Io | None = None) -> str:
    """Remove every key, in the order given, in one validated write; keys the policy does not hold change nothing."""
    for key in keys:
        _refuse_grant_key(key)
        _refuse_operator_key(key, env)
    probe = store.load() if store.exists() else {}
    held = [key for key in keys if unset_key(probe, key)]
    audit = []
    if held:
        def remove(policy):
            old = _commands(policy)
            for key in held:
                unset_key(policy, key)
            if edges:
                audit.extend(_meter_changes(policy, old, edges))
        store.edit(remove)
    for context, text in audit:
        eventlog.append(context.log, text, edges.now().timestamp(), eventlog.limits(context.policy))
    return "".join(f"unset {key} in {store.policy_path}\n" if key in held else
                   f"{key} is not set in {store.policy_path}\n" for key in keys)


def _check(store: PolicyStore, env: Mapping[str, str], home: Path) -> str:
    """Validate the policy, the hang watch list, and the captains' names, and report the role notes."""
    stored = store.load()
    loaded = require_valid(stored, str(store.policy_path))
    load_watch(store.hang_watch_path())
    notes = [*captain_names.check_policy(stored, env["FLEET_MONITOR_FLEET"], env), *armada_policy.notes(loaded),
             *quartermaster_role.check_notes(loaded, env, home), *ignored_settings(loaded)]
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


def _preflight_set(store: PolicyStore, args: argparse.Namespace, edges: Io) -> None:
    """Refuse a meter write before even a repair can change the policy file."""
    if args.command != "set":
        return
    for key in args.assignments[0::2]:
        _refuse_grant_key(key)
        _refuse_operator_key(key, edges.env)
    if not store.exists():
        return
    if not any(".meter.command" in key for key in args.assignments[0::2]):
        return
    policy = copy.deepcopy(store.load())
    old = _commands(policy)
    pairs = _assignment_pairs(args, edges.env)
    _apply_pairs(policy, pairs, edges.env)
    require_valid(policy, "(not written)")
    _meter_changes(policy, old, edges, tuple(key for key, _ in pairs))


def _split_assignments(args: argparse.Namespace, err: TextIO) -> None:
    """Read each KEY=VALUE in a key position as the pair KEY VALUE, splitting at the first =, with a Note."""
    tokens = list(args.assignments)
    split: list[str] = []
    index = 0
    while index < len(tokens):
        key, equals, value = tokens[index].partition("=")
        if equals and key:
            cli_tolerance.note_fix(err, f"read {tokens[index]} as {key}" + (f" {value}" if value else ""))
            split.extend((key, value))
            index += 1
        else:
            split.extend(tokens[index:index + 2])
            index += 2
    args.assignments = split


def _set_usage(parser: cli_tolerance.TolerantParser, args: argparse.Namespace, err: TextIO) -> None:
    """Reject an odd assignment list, and --file combined with anything but one key."""
    if args.command != "set":
        return
    if args.file is None:
        _split_assignments(args, err)
    count = len(args.assignments)
    if args.file is not None and count != 1:
        parser.error("--file sets one key", EXIT_ERROR)
    if args.file is None and count % 2:
        parser.error("set takes KEY VALUE pairs", EXIT_ERROR)


def _check_arguments(parser: cli_tolerance.TolerantParser, args: argparse.Namespace, err: TextIO) -> None:
    """Report set usage errors and a notional-gate word error as usage errors, keeping exit code 1."""
    _set_usage(parser, args, err)
    word_error = meter_cli.gate_word_error(args) if args.command == "notional-gate" else None
    if word_error:
        parser.error(word_error, EXIT_ERROR)


def _writes_policy(args: argparse.Namespace) -> bool:
    """Return whether the command explicitly changes policy.yaml."""
    return args.command in ("set", "unset")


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


def run(args: argparse.Namespace, store: PolicyStore, now: datetime, env: Mapping[str, str],
        home: Path | None = None, *, err: TextIO | None = None, edges: Io | None = None) -> str:
    """Run one command and return what it prints."""
    if args.command == "show":
        return dump_yaml(store.load())
    if args.command == "get":
        value = plain(get_key(plain(store.load()), args.key))
        return dump_yaml(value) if isinstance(value, (dict, list)) else f"{value}\n"
    if args.command == "set":
        return _set(store, args, env, edges)
    if args.command == "unset":
        return _unset(store, args.keys, env, edges)
    if args.command == "prompt":
        return render_wake_sample(store.load_valid())
    if args.command == "check":
        return _check(store, env, home or Path.home())
    return _watch(store, args, now, err or StringIO())


def main(argv: list[str], io: Io) -> int:
    """Run the command; print `Error:` and return 1 on any failure."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR, cwd=io.cwd)
    _check_arguments(parser, args, io.err)
    cli_tolerance.arguments_checked()
    try:
        fleet = require_fleet(args.fleet, io.env, io.cwd)
        io.env = {**io.env, "FLEET_MONITOR_FLEET": fleet}
        store = _policy_store(args, io, fleet)
        _preflight_set(store, args, io)
        _repair(store, args, io.err)
        if args.command == "notional-gate":
            return meter_cli.gate_main(args, meter_cli.Io(env=io.env, home=io.home, cwd=io.cwd, now=io.now,
                                                          out=io.out, err=io.err, herdr_run=io.herdr_run),
                                       policy=store.load_valid())
        io.out.write(run(args, store, io.now(), io.env, io.home, err=io.err, edges=io))
    except (FleetError, file_repair.RepairError) as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR if isinstance(error, file_repair.RepairError) else error.exit_code
    return 0
