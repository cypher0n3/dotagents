"""Create, read, update, and delete agents entries, and run agents from them.

Spec: docs/specs/fleet-config.md, Agent Tool.
"""

from __future__ import annotations

import argparse
import difflib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TextIO

from fleet_config import unique_named

from . import (agent_run, agent_temp, backend_allocation, backends, cli_tolerance, eventlog, fleet_config,
               fleet_rename, kinds, lane_entry, tools, yaml_lite)
from .errors import EXIT_ERROR, EXIT_USAGE, FleetError
from .names import FLEET_SYNONYMS, require_fleet
from .paths import config_dir, state_dir
from .lockfile import locked
from .policy import PolicyStore, fleet_terms

VALUE_KEYS = ("purpose", "kind", "model", "effort", "backend", "captain", "seat_dir", "lane", "role",
              "lifetime", "specializations")
SETTINGS = ("model", "effort", "backend")
TRUST_HELP = ("Trust this home when its repository's main checkout is already trusted: "
              "pass the kind's trust flag or write its trust record for this folder")
LIST_KEY = "args"
_OPTIONS_WITH_VALUE = {"--fleet", "--fleet-name"}


class _Unchanged(Exception):
    """A change that leaves the file as it is; raised inside the write lock, before anything is written."""


@dataclass
class Io:
    """Process edges, injected for tests."""

    env: Mapping[str, str]
    cwd: Path
    home: Path
    now: Callable[[], float]
    out: TextIO
    err: TextIO
    backend_choice: str | None = None
    allocation_override: bool = False
    herdr_run: Callable[[list[str]], str] | None = None
    send_run: Callable[[list[str]], tuple[int, str, str]] | None = None
    mono: Callable[[], float] | None = None
    sleep: Callable[[float], None] | None = None
    # The scheduler queries of a fleet rename; None means this host's own.
    units_run: Callable[[list[str]], tuple[int, str, str]] | None = None
    system: str | None = None


INPUT_EXAMPLE = """agent:
  launch:
    fleet: "alpha"
    name: "Coder"
"""


def main(argv: list[str], io: Io) -> int:
    """Run one entry or agent command."""
    prepared, rejected = _prepare_argv(list(argv))
    args = cli_tolerance.parse(_parser(), prepared)
    try:
        if args.group == "entry":
            if hasattr(args, "key"):
                args.key = _known_key(io, fleet_terms.key(args.key))
            if hasattr(args, "role"):
                args.role = fleet_terms.role(args.role)
            if args.entry_command == "set" and args.key == "role":
                args.value = fleet_terms.role(args.value)
            if args.entry_command == "set":
                _positional_args_as_flags(io, rejected)
        _check_arguments(io, args)
        cli_tolerance.arguments_checked()
        if args.group == "fleet":
            fleet_rename.run(io, args, _entry_api())
            return 0
        fleet = require_fleet(args.fleet, io.env, io.cwd)
        io = replace(io, env={**io.env, "FLEET_MONITOR_FLEET": fleet})
        if args.group == "agent":
            return _agent(io, args, fleet)
        _COMMANDS[args.entry_command](io, args, fleet)
    except cli_tolerance.ToolError as error:
        print(f"Error: {error}", file=io.err)
        return getattr(error, "exit_code", EXIT_ERROR)
    return 0


def _known_key(io: Io, key: str) -> str:
    """Return the entry key that key names in any case; an unknown key is refused, never guessed at."""
    keys = (*VALUE_KEYS, LIST_KEY)
    found = next((known for known in keys if known == key.casefold()), None)
    if found is None:
        near = difflib.get_close_matches(key.casefold(), keys, n=1, cutoff=0.6)
        hint = f"did you mean {near[0]!r}? " if near else ""
        raise FleetError(f"unknown key {key!r}; {hint}valid keys: {', '.join(keys)}")
    if found != key:
        cli_tolerance.note_fix(io.err, f"read {key} as {found}")
    return found


def _positional_args_as_flags(io: Io, rejected: list[str]) -> None:
    """Note that the values given after `set NAME args` were read as --arg values."""
    if rejected:
        cli_tolerance.note_fix(io.err, f"read the values after args as --arg {' --arg '.join(map(repr, rejected))}")


def _check_arguments(io: Io, args) -> None:
    """Report the usage errors that need no file, before a batch runs any operation."""
    if args.group == "agent":
        agent_run.check_arguments(io, args, _usage)
    if args.group != "entry":
        return
    if args.entry_command == "set":
        _check_set(io, args)


def _check_set(io: Io, args) -> None:
    if args.arg and args.key != LIST_KEY:
        _usage(io, f"--arg applies only to args; entry set {args.name} {args.key} takes one VALUE")
    if args.key == LIST_KEY:
        if not args.arg:
            _usage(io, f"entry set {args.name} args needs --arg VALUE; entry unset {args.name} args removes the list")
    elif args.key in VALUE_KEYS and args.value is None:
        _usage(io, f"entry set {args.name} {args.key} needs a VALUE")


def _agent(io: Io, args, fleet: str) -> int:
    """Dispatch one agent command. The entry helpers stay the one writer and the one reader."""
    return agent_run.run(io, args, fleet, agent_run.Api(
        loaded=_loaded, find=_find, entries=_entries, append=_append, emit=_emit, kind=_kind,
        problems=_problems, usage=_usage))


def _usage(io: Io, message: str) -> None:
    """Exit with a usage error. The message names the form the operator should use."""
    print(f"usage: {message}", file=io.err)
    raise SystemExit(EXIT_USAGE)


def _prepare_argv(argv: list[str]) -> tuple[list[str], list[str]]:
    """Bind every --arg to the next word, and lift a positional args value out of set's argv."""
    return _reject_positional_args(_bind_arg_values(argv))


def _bind_arg_values(argv: list[str]) -> list[str]:
    """Return argv with each bare --arg glued to the following word, even when that word starts with a dash."""
    bound = []
    index = 0
    while index < len(argv):
        if argv[index] == "--arg" and index + 1 < len(argv):
            bound.append("--arg=" + argv[index + 1])
            index += 2
            continue
        bound.append(argv[index])
        index += 1
    return bound


def _command_index(argv: list[str], command: str) -> int | None:
    """Return the index of entry's command word, or None when this argv is a different entry command."""
    if "entry" not in argv:
        return None
    index = argv.index("entry") + 1
    while index < len(argv):
        word = argv[index]
        if word in _OPTIONS_WITH_VALUE and index + 1 < len(argv):
            index += 2
            continue
        if word.startswith("--"):
            index += 1
            continue
        return index if word == command else None
    return None


def _reject_positional_args(argv: list[str]) -> tuple[list[str], list[str]]:
    """Return argv with each positional args value turned into --arg=VALUE where it stood, and those values.

    The key is matched in any case, and as the singular, so the key check reports it instead of argparse.
    """
    set_at = _command_index(argv, "set")
    if set_at is None:
        return argv, []
    ordered: list[str] = []
    positionals: list[str] = []
    values: list[str] = []
    index = set_at + 1
    while index < len(argv):
        word = argv[index]
        if word in _OPTIONS_WITH_VALUE and index + 1 < len(argv):
            ordered.extend((word, argv[index + 1]))
            index += 2
        elif _is_bound_option(word):
            ordered.append(word)
            index += 1
        elif word == "--":
            ordered.extend(argv[index:])
            break
        else:
            positionals.append(word)
            if len(positionals) > 2:
                values.append(word)
                word = "--arg=" + word
            ordered.append(word)
            index += 1
    if len(positionals) < 3 or positionals[1].casefold() not in (LIST_KEY, "arg"):
        return argv, []
    return argv[:set_at + 1] + ordered, values


def _is_bound_option(word: str) -> bool:
    """Return whether word is an option whose value is already attached with =."""
    return word.startswith("--arg=") or word.startswith("--fleet=") or word.startswith("--fleet-name=")


def _parser():
    """Return the entry and agent command parser."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="fleet_agents.py", description="Edit and run the agents map.",
                                          synonyms=FLEET_SYNONYMS, checks_after_parse=True)
    groups = parser.add_subparsers(dest="group", required=True)
    entry = groups.add_parser("entry", help="Edit the agents map")
    _agent_parser(groups.add_parser("agent", help="Launch, relaunch, stop, or check agents"))
    fleet_rename.add_parser(groups)
    commands = entry.add_subparsers(dest="entry_command", required=True)
    listing = _fleet(commands.add_parser("list", help="List entries"))
    listing.add_argument("--captain", "--lead", help="Only entries dispatched by this captain")
    _fleet(commands.add_parser("show", help="Show one entry")).add_argument("name")
    add = _fleet(commands.add_parser("add", help="Add an entry"))
    add.add_argument("name")
    add.add_argument("--purpose", required=True)
    add.add_argument("--kind", required=True)
    add.add_argument("--model")
    add.add_argument("--effort")
    add.add_argument("--backend")
    add.add_argument("--captain", "--lead")
    add.add_argument("--seat-dir")
    add.add_argument("--lane")
    add.add_argument("--role")
    add.add_argument("--lifetime", choices=("persistent", "on-call"))
    add.add_argument("--specializations", help="Informational text or a YAML flow list of strings")
    add.add_argument("--arg", action="append", default=None,
                     help="One extra launch argument; repeat to build the list")
    change = _fleet(commands.add_parser("set", help="Set one value or replace args"))
    change.add_argument("name")
    change.add_argument("key")
    change.add_argument("value", nargs="?")
    change.add_argument("--arg", action="append", default=None,
                        help="Replace args with these values, in order")
    clear = _fleet(commands.add_parser("unset", help="Remove one key"))
    clear.add_argument("name")
    clear.add_argument("key")
    _fleet(commands.add_parser("remove", help="Delete an entry")).add_argument("name")
    _fleet(commands.add_parser("validate", help="Check the file; changes nothing"))
    lane = _fleet(commands.add_parser("lane", help="Turn an agent into a peer of a lane"))
    lane.add_argument("--from", dest="source", required=True, help="The agent to move into the lane")
    lane.add_argument("--lane", required=True, help="The lane name")
    lane.add_argument("--peer", help="The peer's name (default: the agent's name)")
    lane.add_argument("--add", type=int, default=0, help="Make sure the lane has N more peers")
    lane.add_argument("--dry-run", action="store_true", help="Print the plan and change nothing")
    rename = _fleet(commands.add_parser("rename", help="Rename a stopped agent everywhere it is named"))
    rename.add_argument("old")
    rename.add_argument("new")
    rename.add_argument("--dry-run", action="store_true", help="Print the plan and change nothing")
    return parser


def _agent_parser(agent) -> None:
    """Add launch, relaunch, stop, temp, and check."""
    commands = agent.add_subparsers(dest="agent_command", required=True)
    launch = _fleet(commands.add_parser("launch", help="Start a listed agent that is not running"))
    launch.add_argument("name")
    launch.add_argument("pane", nargs="?")
    launch.add_argument("--dry-run", action="store_true")
    launch.add_argument("--over-allocation", action="store_true")
    launch.add_argument("--budget-override", action="store_true", help="Operator: start despite a budget rule")
    launch.add_argument("--trust", action="store_true", help=TRUST_HELP)
    relaunch = _fleet(commands.add_parser("relaunch", help="Exit an agent and start it again in the same pane"))
    relaunch.add_argument("name")
    relaunch.add_argument("--fresh", action="store_true")
    relaunch.add_argument("--session")
    relaunch.add_argument("--wait", type=float, help="Seconds to wait for a working turn to end")
    relaunch.add_argument("--dry-run", action="store_true")
    relaunch.add_argument("--over-allocation", action="store_true")
    relaunch.add_argument("--budget-override", action="store_true", help="Operator: start despite a budget rule")
    relaunch.add_argument("--trust", action="store_true", help=TRUST_HELP)
    stop = _fleet(commands.add_parser("stop", help="Exit an agent and leave its tab open"))
    stop.add_argument("name")
    stop.add_argument("--wait", type=float, help="Seconds to wait for a working turn to end")
    stop.add_argument("--dry-run", action="store_true")
    temp = _fleet(commands.add_parser("temp", help="Record a live seat with no entry as this fleet's temporary agent",
                                      epilog=agent_temp.EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter))
    temp.add_argument("name")
    cli_tolerance.output.add_output_switches(
        _fleet(commands.add_parser("check", help="Report differences between the map and live agents")))


def _fleet(command):
    """Add the fleet selector every fleet tool already uses."""
    command.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    return command


def _list(io: Io, args, _fleet: str) -> None:
    config, _path, document = _loaded(io)
    entries = _entries(document)
    if args.captain:
        entries = {name: entry for name, entry in entries.items()
                   if str(entry.get("captain", "")).casefold() == args.captain.casefold()}
    _emit(io, {name: _view(config, name, entry) for name, entry in entries.items()})


def _show(io: Io, args, _fleet: str) -> None:
    config, _path, document = _loaded(io)
    entries = _entries(document)
    key = _find(entries, args.name)
    _emit(io, {key: _view(config, key, entries[key])})


def _add(io: Io, args, fleet: str) -> None:
    fields = {"purpose": args.purpose, "kind": args.kind}
    for key in ("model", "effort", "backend", "captain", "seat_dir", "lane", "role", "lifetime", "specializations"):
        if getattr(args, key):
            fields[key] = _metadata_value(key, getattr(args, key))
    if args.arg:
        fields[LIST_KEY] = list(args.arg)

    def change(entries: dict) -> tuple[object, object]:
        existing = unique_named(entries, args.name, error=FleetError)
        if existing is not None:
            differing = [key for key in (*fields, *entries[existing]) if entries[existing].get(key) != fields.get(key)]
            if not differing:
                raise _Unchanged(f"agent {existing} already exists with these values; nothing to add")
            raise FleetError(f"agent {args.name!r} already exists with other values for "
                             f"{', '.join(dict.fromkeys(differing))}; use entry set")
        entries[args.name] = fields
        return None, dict(fields)

    _commit(io, fleet, "add", args.name, change)


def _set(io: Io, args, fleet: str) -> None:
    """Set one key; _check_set has already refused a missing or misplaced value."""
    if args.key == LIST_KEY:
        _assign(io, fleet, args, list(args.arg))
        return
    _assign(io, fleet, args, _metadata_value(args.key, args.value))


def _metadata_value(key: str, value: str) -> object:
    """Read a specialization list without interpreting its contents or changing launch settings."""
    if key not in ("specializations", "backend") or not value.startswith("["):
        return value
    try:
        return yaml_lite.loads("value: " + value)["value"]
    except yaml_lite.YamlLiteError as error:
        raise FleetError(f"invalid {key} list: {error}") from error


def _assign(io: Io, fleet: str, args, value: object) -> None:
    """Set one key on the named entry to value."""

    def change(entries: dict) -> tuple[object, object]:
        key = _find(entries, args.name)
        old = entries[key].get(args.key)
        entries[key][args.key] = value
        return old, value

    _commit(io, fleet, "set", args.name, change, key=args.key)


def _unset(io: Io, args, fleet: str) -> None:
    def change(entries: dict) -> tuple[object, object]:
        key = _find(entries, args.name)
        if args.key not in entries[key]:
            raise _Unchanged(f"{key} has no {args.key}; nothing to remove")
        old = entries[key].pop(args.key)
        return old, None

    _commit(io, fleet, "unset", args.name, change, key=args.key)


def _remove(io: Io, args, fleet: str) -> None:
    def change(entries: dict) -> tuple[object, object]:
        key = _find(entries, args.name)
        return dict(entries.pop(key)), None

    _commit(io, fleet, "remove", args.name, change)


def _validate(io: Io, _args, fleet: str) -> None:
    fleet_config.load(io.env, io.cwd, notes=io.err)
    config, path, document = _loaded(io)
    config.ensure_agents(io.err, dry_run=True)
    problems = _problems(config, _entries(document), io, fleet)
    problems.extend(config.lane_problems(missing_ok=True))
    if problems:
        raise FleetError("; ".join(problems))
    _emit(io, {"valid": True, "path": str(path)})


def _entry_api() -> lane_entry.Api:
    return lane_entry.Api(loaded=_loaded, find=_find, write=_write, append=_append, emit=_emit)


def _lane(io: Io, args, fleet: str) -> None:
    lane_entry.run(io, args, fleet, _entry_api())


def _rename(io: Io, args, fleet: str) -> None:
    lane_entry.rename(io, args, fleet, _entry_api())


def _loaded(io: Io) -> tuple[object, Path, dict]:
    """Return the config, the project file, and its document. A missing file is an empty map."""
    config = fleet_config.load(io.env, io.cwd)
    path = fleet_config.writable_path(config)
    document = yaml_lite.load(path) if path.is_file() else yaml_lite.CommentedMap()
    if not isinstance(document, dict):
        raise FleetError(f"{path} must hold a YAML mapping")
    if config.fleet_name is not None:
        document = document["fleets"][config.fleet_name]
    fleet_terms.config(document)
    return config, path, document


def _commit(io: Io, fleet: str, action: str, name: str, change: Callable[[dict], tuple[object, object]],
            *, key: str = "") -> None:
    """Validate and write the edited document, then append the old and new values while still holding the lock."""

    def written(old: object, new: object) -> None:
        subject = f"{action} {name}" + (f" {key}" if key else "")
        _append(io, fleet, f"agents {subject} old={_span(old)} new={_span(new)}")
        _emit(io, {"action": action, "name": name})

    try:
        _write(io, fleet, change, written=written)
    except _Unchanged as unchanged:
        cli_tolerance.note_fix(io.err, str(unchanged))
        _emit(io, {"action": action, "name": name, "result": "unchanged"})


def _write(io: Io, fleet: str, change: Callable[[dict], tuple[object, object]], *, dry_run: bool = False,
           written: Callable[[object, object], None] | None = None) -> tuple[object, object]:
    """Apply change to the agents map and validate the result; unless dry_run, write it and call written.

    The lock covers the load, the change, the validation, the write, and written, the same lock a policy edit holds.
    """
    config = fleet_config.load(io.env, io.cwd)
    path = fleet_config.writable_path(config)
    with locked(path):
        config, path, document = _loaded(io)
        entries = _agents(document)
        old, new = change(entries)
        fleet_config.check_document(path, document, config.work_root)
        problems = _problems(config, _plain_entries(entries), io, fleet)
        if problems:
            raise FleetError("; ".join(problems))
        if dry_run:
            return old, new
        config_dir(io.env, io.home, fleet, adopt=True)
        if config.fleet_name is not None:
            container = yaml_lite.load(path)
            container["fleets"][config.fleet_name] = document
        else:
            container = document
        fleet_terms.config(container)
        yaml_lite.dump_checked(container, path, tools.FLEET_AGENTS)
        if written is not None:
            written(old, new)
    return old, new


def _agents(document: dict) -> dict:
    entries = document.get("agents")
    if entries is None:
        entries = yaml_lite.CommentedMap()
        document["agents"] = entries
    if not isinstance(entries, dict):
        raise FleetError("agents must be a mapping")
    return entries


def _entries(document: dict) -> dict:
    entries = document.get("agents") or {}
    if not isinstance(entries, dict):
        raise FleetError("agents must be a mapping")
    return entries


def _find(entries: dict, name: str) -> str:
    key = unique_named(entries, name, error=FleetError)
    if key is None:
        peers = [key for key, entry in entries.items() if str(entry.get("lane", "")).casefold() == name.casefold()]
        if peers:
            raise FleetError(f"lane {name!r} is not an agent address; agents: {', '.join(peers)}")
        known = ", ".join(entries) if entries else "(none)"
        raise FleetError(f"unknown agent {name!r}; known: {known}")
    return key


def _view(config, name: str, entry: dict) -> dict:
    shown = {**config.entries.get(name, {}), **entry}
    shown["home"] = str(config.planned_home(name))
    shown["inbox"] = str(config.planned_inbox_dir(name))
    return shown


def _problems(config, entries: dict, io: Io, fleet: str) -> list[str]:
    """Return cross-check failures. The schema and the case rule already ran."""
    try:
        merged = kinds.load_kinds(config.kinds)
    except FleetError as error:
        return [str(error)]
    registry, reg_problems = _load_registry_and_problems(entries, io, fleet)
    problems = _entry_problems(entries, merged, registry)
    problems.extend(reg_problems)
    problems.extend(config.lane_problems(entries, check_folders=False))
    return problems


def _entry_problems(entries: dict, merged: dict, registry: list[dict] | None) -> list[str]:
    folded = {name.casefold() for name in entries}
    problems = []
    for name, entry in entries.items():
        spec = _kind(merged, str(entry.get("kind", "")))
        if spec is None:
            problems.append(f"{name}: kind {entry.get('kind')} does not exist")
            continue
        captain = entry.get("captain")
        if captain and str(captain).casefold() not in folded:
            problems.append(f"{name}: captain {captain} does not exist")
        templates = spec.get("setting_args") or {}
        for setting in SETTINGS:
            if not entry.get(setting) or templates.get(setting):
                continue
            if setting == "backend" and not any(
                    backends.local_backend({"backend": backend}, registry) is not None
                    for backend in backend_allocation.names(entry)):
                continue
            problems.append(f"{name}: kind {entry.get('kind')} has no template for {setting}")
    return problems


def _load_registry_and_problems(entries: dict, io: Io, fleet: str) -> tuple[list[dict] | None, list[str]]:
    wanted = [name for entry in entries.values() for name in backend_allocation.names(entry)]
    try:
        registry = _registry(io, fleet)
    except FleetError as error:
        return None, [str(error)] if wanted and not io.allocation_override else []
    names = {item["name"] for item in registry}
    problems = []
    for agent, entry in entries.items():
        try:
            wanted = backend_allocation.candidates(entry, registry)
        except FleetError as error:
            problems.append(f"{agent}: {error}")
            continue
        for backend in wanted:
            if backend not in names:
                problems.append(f"{agent}: backend {backend} is not in the registry")
    return registry, problems


def _kind(merged: dict, name: str) -> dict | None:
    key = unique_named(merged, name, error=FleetError)
    return merged[key] if key is not None else None


def _registry(io: Io, fleet: str) -> list[dict]:
    directory = config_dir(io.env, io.home, fleet)
    store = PolicyStore(directory)
    policy = store.load_valid() if store.exists() else {}
    path = backends.registry_path(policy, io.env, io.home)
    if not path.is_file():
        raise FleetError(f"backend registry {path} is missing")
    return backends.load_registry(path)


def _append(io: Io, fleet: str, text: str) -> None:
    path = state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG
    eventlog.append(path, text, io.now(), eventlog.limits(None))


def _emit(io: Io, data: dict) -> None:
    io.out.write(yaml_lite.dumps(data))


def _plain_entries(entries: dict) -> dict:
    return {str(key): dict(value) for key, value in entries.items()}


def _span(value: object) -> str:
    return "absent" if value is None else json.dumps(value, ensure_ascii=True, sort_keys=True)


_COMMANDS = {
    "list": _list, "show": _show, "add": _add, "set": _set, "unset": _unset, "remove": _remove,
    "validate": _validate, "lane": _lane, "rename": _rename,
}
