"""fleet_backends.py: manage the host backend registry (R-FLEET-142, R-FLEET-143)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import admiral_role, backend_ops, backend_usage, backends, cli_tolerance, quartermaster_role, eventlog
from .backend_parser import build_parser
from .errors import FleetError
from .herdr import Herdr, Runner, subprocess_runner
from .paths import config_dir, configured_fleets, state_dir, state_root
from .policy import PolicyStore
from .yamlio import dump_yaml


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
    fetch: backends.Fetch = backends.fetch_url


@dataclass(frozen=True)
class FleetRegistry:
    """One configured fleet's resolved registry path or policy error."""

    fleet: str
    directory: Path
    path: Path | None
    error: str | None


def _inspect_fleets(io: Io) -> list[FleetRegistry]:
    results: list[FleetRegistry] = []
    for name, directory in configured_fleets(io.env, io.home):
        try:
            pol = PolicyStore(directory).load_valid()
            results.append(FleetRegistry(name, directory, backends.registry_path(pol, io.env, io.home), None))
        except FleetError as error:
            results.append(FleetRegistry(name, directory, None, str(error)))
    return results


def _distinct_paths(infos: list[FleetRegistry]) -> list[Path]:
    paths: list[Path] = []
    seen: set[Path] = set()
    for info in infos:
        if info.path is not None and info.path.resolve() not in seen:
            seen.add(info.path.resolve())
            paths.append(info.path)
    return paths


def _explicit_path(args: argparse.Namespace, io: Io) -> Path | None:
    if args.registry is not None:
        return args.registry
    fleet_name = getattr(args, "usage_fleet", None) or args.fleet
    if fleet_name:
        store = PolicyStore(config_dir(io.env, io.home, fleet_name))
        if store.exists():
            return backends.registry_path(store.load_valid(), io.env, io.home)
        return backends.default_registry_path(io.env, io.home)
    return None


@dataclass(frozen=True)
class ReadTarget:
    """The registries a read command reads and the fleets it reports on and cross-checks.

    explicit is set when --registry or --fleet named the registry: list, show, and usage then read it directly,
    without the unknown-fleet or registry-tag handling (docs/specs/backend-capacity.md); validate still
    cross-checks the fleets.
    """

    paths: list[Path]
    fleets: list[FleetRegistry]
    explicit: bool = False


def _read_target(args: argparse.Namespace, io: Io) -> ReadTarget:
    """Return the registries and fleets for a read: one explicit registry, else every fleet's own registry."""
    explicit = _explicit_path(args, io)
    if explicit is None:
        infos = _inspect_fleets(io)
        return ReadTarget(_distinct_paths(infos) if infos else [backends.default_registry_path(io.env, io.home)],
                          infos)
    fleet_name = getattr(args, "usage_fleet", None) or args.fleet
    pairs = [(fleet_name, config_dir(io.env, io.home, fleet_name))] if fleet_name else configured_fleets(
        io.env, io.home)
    fleets = []
    for name, directory in pairs:
        try:
            if PolicyStore(directory).exists():
                PolicyStore(directory).load_valid()
            fleets.append(FleetRegistry(name, directory, explicit, None))
        except FleetError as error:
            fleets.append(FleetRegistry(name, directory, None, str(error)))
    return ReadTarget([explicit], fleets, explicit=True)


def _resolve_write_path(args: argparse.Namespace, io: Io) -> Path:
    explicit = _explicit_path(args, io)
    if explicit is not None:
        return explicit
    infos = _inspect_fleets(io)
    if not infos:
        return backends.default_registry_path(io.env, io.home)
    for info in infos:
        if info.error is not None:
            raise FleetError(f"cannot resolve backend registry for fleet {info.fleet}: {info.error}")
    if len(_distinct_paths(infos)) > 1:
        details = ", ".join(f"{info.fleet}={info.path}" for info in infos)
        raise FleetError(
            f"configured fleets resolve to different backend registries ({details}); "
            "pass --fleet NAME or --registry PATH"
        )
    return infos[0].path or backends.default_registry_path(io.env, io.home)


def _event_log_target(args: argparse.Namespace, io: Io) -> tuple[Path, eventlog.Limits]:
    if args.fleet:
        store = PolicyStore(config_dir(io.env, io.home, args.fleet))
        limits = eventlog.limits(store.load_valid()) if store.exists() else eventlog.limits(None)
        return state_dir(io.env, io.home, args.fleet) / eventlog.EVENT_LOG, limits
    fleets = configured_fleets(io.env, io.home)
    for fleet_name, directory in fleets:
        try:
            pol = PolicyStore(directory).load_valid()
        except FleetError:
            continue
        if admiral_role.infrastructure(pol).get("name"):
            return state_dir(io.env, io.home, fleet_name) / eventlog.EVENT_LOG, eventlog.limits(pol)
    if len(fleets) == 1:
        fleet_name, directory = fleets[0]
        try:
            pol = PolicyStore(directory).load_valid()
            return state_dir(io.env, io.home, fleet_name) / eventlog.EVENT_LOG, eventlog.limits(pol)
        except FleetError:
            pass
    return state_root(io.env, io.home) / eventlog.EVENT_LOG, eventlog.limits(None)


def _guard_writer(io: Io) -> quartermaster_role.Caller:
    role_holder = quartermaster_role.host_quartermaster_name(io.env, io.home)
    who = role_holder or "the operator"
    message = f"backend registry changes belong to the admiral or configured quartermaster ({who})"
    return quartermaster_role.check_pane_caller(io.env, Herdr(io.herdr_run), role_holder, message)


def _run_mutation(args: argparse.Namespace, io: Io) -> str:
    caller = _guard_writer(io)
    if args.fleet and args.registry is None:
        config_dir(io.env, io.home, args.fleet, adopt=True)
    path = _resolve_write_path(args, io)
    log_path, limits = _event_log_target(args, io)
    if args.command == "add":
        output, event = backend_ops.add_entry(path, args, caller)
    elif args.command == "set":
        output, event = backend_ops.set_entry(path, args, caller)
    elif args.command == "unset":
        output, event = backend_ops.unset_entry(path, args, caller)
    elif args.command == "limit":
        output, event = backend_ops.edit_limit(path, args, caller)
    else:
        output, event = backend_ops.remove_entry(path, args, io.env, io.home, caller)
    eventlog.append(log_path, event, io.now().timestamp(), limits)
    return output


def _warn_invalid(target: ReadTarget, err: TextIO) -> list[dict]:
    """Warn about each fleet whose policy is invalid and return them as unknown; none for an explicit registry."""
    unknown: list[dict] = []
    for info in [] if target.explicit else target.fleets:
        if info.error is not None:
            print(f"Warning: fleet {info.fleet}: {info.error}", file=err)
            unknown.append({"fleet": info.fleet, "registry": "unknown", "error": info.error})
    return unknown


def _registries(paths: list[Path], err: TextIO, unknown: list[dict]) -> list[tuple[Path, list[dict]]]:
    """Load each registry; an unreadable one is an error when it is the only one, else a warning."""
    loaded = []
    for path in paths:
        try:
            loaded.append((path, backends.load_registry(path)))
        except FleetError as error:
            if len(paths) == 1:
                raise
            print(f"Warning: registry {path}: {error}", file=err)
            unknown.append({"registry": str(path), "status": "unknown", "error": str(error)})
    return loaded


def _tag_registry(target: ReadTarget) -> bool:
    """Tag entries with their registry when they come from more than one, or a fleet's registry is unknown."""
    return not target.explicit and (len(target.paths) > 1 or any(info.error is not None for info in target.fleets))


def _tagged(entry: dict, path: Path, target: ReadTarget) -> dict:
    """Return the entry, with its registry path when _tag_registry says so."""
    return {**entry, "registry": str(path)} if _tag_registry(target) else dict(entry)


def _run_read_list(args: argparse.Namespace, io: Io, target: ReadTarget) -> str:
    unknown = _warn_invalid(target, io.err)
    entries = [_tagged(entry, path, target) for path, loaded in _registries(target.paths, io.err, [])
               for entry in loaded if not args.backend_type or entry.get("type") == args.backend_type]
    doc: dict = {"backends": cli_tolerance.output.cap(entries, args.all)}
    if unknown:
        doc["unknown_fleets"] = unknown
    line = cli_tolerance.output.summary(f"{len(entries)} backends listed" if entries else "no backends match")
    return f"{dump_yaml(doc)}{line}\n"


def _run_read_show(args: argparse.Namespace, io: Io, target: ReadTarget) -> str:
    unknown = _warn_invalid(target, io.err)
    loaded = _registries(target.paths, io.err, unknown)
    matches = [_tagged(entry, path, target) for path, entries in loaded
               for entry in entries if entry.get("name") == args.name]
    if not matches:
        if unknown:
            return dump_yaml({"name": args.name, "status": "unknown", "unknown_fleets": unknown})
        backend_ops.find_entry([entry for _path, entries in loaded for entry in entries], args.name)
    doc: dict = matches[0] if len(matches) == 1 else {"backends": matches}
    if unknown:
        doc["unknown_fleets"] = unknown
    return dump_yaml(doc)


def _run_read_validate(io: Io, target: ReadTarget) -> str:
    problems = [f"fleet {info.fleet}: {info.error}" for info in target.fleets if info.error is not None]
    if len(target.paths) > 1:
        details = ", ".join(f"{info.fleet}={info.path}" for info in target.fleets if info.path is not None)
        problems.append(f"configured fleets resolve to different backend registries ({details})")
    for path in target.paths:
        try:
            registry = backends.load_registry(path)
        except FleetError as error:
            problems.append(str(error))
            continue
        for info in target.fleets:
            store = PolicyStore(info.directory)
            if info.path is not None and info.path.resolve() == path.resolve() and store.exists():
                problems.extend(backends.entry_backend_problems(store.load_valid(), registry, path, io.env))
    if problems:
        raise FleetError("; ".join(problems))
    return f"backend registry OK: {target.paths[0]}\n"


def _stderr_warning(io: Io):
    """Return a writer of one `Warning:` line on standard error."""
    return lambda message: io.err.write(f"Warning: {message}\n")


def _run_read(args: argparse.Namespace, io: Io) -> tuple[int, str]:
    target = _read_target(args, io)
    if args.command == "list":
        return 0, _run_read_list(args, io, target)
    if args.command == "show":
        return 0, _run_read_show(args, io, target)
    if args.command == "validate":
        return 0, _run_read_validate(io, target)
    _warn_invalid(target, io.err)
    fleets = [(info.fleet, info.directory, None if target.explicit else info.error) for info in target.fleets]
    return backend_usage.render_usage(target.paths, fleets, io.env, herdr=Herdr(io.herdr_run), fetch=io.fetch,
                                      tag_registry=_tag_registry(target),
                                      explicit_warn=_stderr_warning(io) if target.explicit else None)


def main(argv: list[str], io: Io) -> int:
    """Run one fleet_backends.py command; print `Error:` and return 1 on failure."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    try:
        backend_ops.check_arguments(args)
        cli_tolerance.arguments_checked()
        if args.command in ("list", "show", "validate", "usage"):
            code, output = _run_read(args, io)
            if args.command == "list":
                cli_tolerance.output.emit(output, io.out, io.err, "fleet_backends.py", io.env)
            else:
                io.out.write(output)
            return code
        io.out.write(_run_mutation(args, io))
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    return 0
