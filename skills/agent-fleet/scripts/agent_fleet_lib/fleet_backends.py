"""fleet_backends.py: manage the host backend registry (R-FLEET-142, R-FLEET-143)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import backend_ops, backend_usage, backends, cli_tolerance, quartermaster_role, eventlog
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
        if (pol.get("quartermaster") or {}).get("name"):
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
    message = f"backend registry changes belong to the quartermaster ({who})"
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


def _warn_invalid(infos: list[FleetRegistry], err: TextIO) -> list[dict]:
    unknown: list[dict] = []
    for info in infos:
        if info.error is not None:
            print(f"Warning: fleet {info.fleet}: {info.error}", file=err)
            unknown.append({"fleet": info.fleet, "registry": "unknown", "error": info.error})
    return unknown


def _run_read_list(args: argparse.Namespace, io: Io, infos: list[FleetRegistry]) -> str:
    unknown = _warn_invalid(infos, io.err)
    paths = _distinct_paths(infos)
    entries: list[dict] = []
    for path in paths:
        try:
            loaded = backends.load_registry(path)
        except FleetError as error:
            print(f"Warning: registry {path}: {error}", file=io.err)
            continue
        for entry in loaded:
            if args.backend_type and entry.get("type") != args.backend_type:
                continue
            entries.append({**entry, "registry": str(path)})
    doc: dict = {"backends": entries}
    if unknown:
        doc["unknown_fleets"] = unknown
    return dump_yaml(doc)


def _run_read_show(args: argparse.Namespace, io: Io, infos: list[FleetRegistry]) -> str:
    unknown = _warn_invalid(infos, io.err)
    matches: list[dict] = []
    known: set[str] = set()
    for path in _distinct_paths(infos):
        try:
            loaded = backends.load_registry(path)
        except FleetError as error:
            print(f"Warning: registry {path}: {error}", file=io.err)
            unknown.append({"registry": str(path), "status": "unknown", "error": str(error)})
            continue
        for entry in loaded:
            known.add(str(entry.get("name", "")))
            if entry.get("name") == args.name:
                matches.append({**entry, "registry": str(path)})
    if not matches:
        if unknown:
            return dump_yaml({"name": args.name, "status": "unknown", "unknown_fleets": unknown})
        known_text = ", ".join(sorted(known)) if known else "(none)"
        raise FleetError(f"unknown backend {args.name!r}; known backends: {known_text}")
    doc: dict = dict(matches[0]) if len(matches) == 1 else {"backends": matches}
    if unknown:
        doc["unknown_fleets"] = unknown
    return dump_yaml(doc)


def _run_read_validate(io: Io, infos: list[FleetRegistry]) -> str:
    problems: list[str] = []
    for info in infos:
        if info.error is not None:
            problems.append(f"fleet {info.fleet}: {info.error}")
    valid_infos = [info for info in infos if info.path is not None]
    if len(_distinct_paths(valid_infos)) > 1:
        details = ", ".join(f"{info.fleet}={info.path}" for info in valid_infos)
        problems.append(f"configured fleets resolve to different backend registries ({details})")
    for path in _distinct_paths(valid_infos):
        try:
            registry = backends.load_registry(path)
        except FleetError as error:
            problems.append(str(error))
            continue
        for info in valid_infos:
            if info.path is not None and info.path.resolve() == path.resolve():
                pol = PolicyStore(info.directory).load_valid()
                problems.extend(backends.entry_backend_problems(pol, registry, path, io.env))
    if problems:
        raise FleetError("; ".join(problems))
    return f"backend registry OK: {valid_infos[0].path}\n"


def _run_read_single(path: Path, args: argparse.Namespace, io: Io) -> tuple[int, str]:
    if args.command == "list":
        entries = backends.load_registry(path)
        if args.backend_type:
            entries = [entry for entry in entries if entry.get("type") == args.backend_type]
        return 0, dump_yaml({"backends": entries})
    if args.command == "show":
        return 0, dump_yaml(backend_ops.find_entry(backends.load_registry(path), args.name))
    if args.command == "validate":
        return 0, backend_ops.validate_registry(path, args.fleet, io.env, io.home)
    fleet_filter = args.usage_fleet or args.fleet
    return backend_usage.render_usage(
        path, io.env, io.home, herdr=Herdr(io.herdr_run), fetch=io.fetch, fleet_filter=fleet_filter,
    )


def _run_read(args: argparse.Namespace, io: Io) -> tuple[int, str]:
    explicit = _explicit_path(args, io)
    if explicit is not None:
        return _run_read_single(explicit, args, io)
    infos = _inspect_fleets(io)
    if not infos:
        return _run_read_single(backends.default_registry_path(io.env, io.home), args, io)
    has_errors = any(info.error is not None for info in infos)
    paths = _distinct_paths(infos)
    if not has_errors and len(paths) == 1:
        return _run_read_single(paths[0], args, io)
    if args.command == "list":
        return 0, _run_read_list(args, io, infos)
    if args.command == "show":
        return 0, _run_read_show(args, io, infos)
    if args.command == "validate":
        return 0, _run_read_validate(io, infos)
    _warn_invalid(infos, io.err)
    fleet_tuples = [(info.fleet, info.directory, info.path, info.error) for info in infos]
    return backend_usage.render_usage_multi(fleet_tuples, io.env, herdr=Herdr(io.herdr_run), fetch=io.fetch)


def main(argv: list[str], io: Io) -> int:
    """Run one fleet_backends.py command; print `Error:` and return 1 on failure."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    try:
        backend_ops.check_arguments(args)
        cli_tolerance.arguments_checked()
        if args.command in ("list", "show", "validate", "usage"):
            code, output = _run_read(args, io)
            io.out.write(output)
            return code
        io.out.write(_run_mutation(args, io))
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    return 0
