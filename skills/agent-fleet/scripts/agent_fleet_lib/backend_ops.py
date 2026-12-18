"""Registry mutation operations for `fleet_backends.py` (R-FLEET-142, R-FLEET-143)."""

from __future__ import annotations

import argparse
import copy
import re
from pathlib import Path

from . import backends, quartermaster_role
from .errors import FleetError
from .lockfile import locked
from .paths import config_dir, configured_fleets
from .policy import PolicyStore
from .yamlio import atomic_write, dump_yaml, load_mapping, plain_mapping

RULING_PATTERN = re.compile(r"^[^:\s]+:[0-9]+$")
SCALAR_KEYS = ("lanes", "status", "notes", "endpoint", "type")
UNSETTABLE_KEYS = ("notes", "load")


def require_ruling(ruling: str | None, required: bool, action: str) -> str | None:
    """Validate optional/required --ruling <log-id>:<number>."""
    if ruling is None:
        if required:
            raise FleetError(f"{action} requires --ruling <log-id>:<number> when not run by the operator")
        return None
    if not RULING_PATTERN.fullmatch(ruling):
        raise FleetError(f"invalid --ruling {ruling!r}; expected <log-id>:<number>")
    return ruling


def load_doc_for_edit(path: Path, create_if_missing: bool = False) -> dict:
    """Load the registry mapping for round-trip edit, or return an empty document when creating."""
    if not path.is_file():
        if create_if_missing:
            return {"backends": []}
        raise FleetError(f"backend registry does not exist: {path}")
    data = load_mapping(path)
    if "backends" not in data or not isinstance(data["backends"], list):
        raise FleetError(f"invalid backend registry {path}: $.backends must be a list")
    return data


def find_entry(entries: list[dict], name: str) -> dict:
    """Return the named backend entry or raise FleetError listing known names."""
    for entry in entries:
        if entry.get("name") == name:
            return entry
    known = sorted(str(entry.get("name", "")) for entry in entries)
    known_text = ", ".join(known) if known else "(none)"
    raise FleetError(f"unknown backend {name!r}; known backends: {known_text}")


def validate_and_write(path: Path, doc: dict) -> None:
    """Validate doc against the registry schema and extra rules, then write atomically."""
    errs = backends.registry_errors(plain_mapping(doc))
    if errs:
        raise FleetError(f"invalid backend registry {path}: " + "; ".join(errs))
    atomic_write(path, dump_yaml(doc))


def sanitize_for_log(entry: dict) -> dict:
    """Return a plain copy of entry without endpoint so private addresses never enter event logs."""
    return {k: v for k, v in plain_mapping(entry).items() if k != "endpoint"}


def add_entry(path: Path, args: argparse.Namespace, caller: quartermaster_role.Caller) -> tuple[str, str]:
    """Add a new entry to the registry; return (output, event_text)."""
    ruling = require_ruling(args.ruling, caller.role != "operator", "add")
    with locked(path):
        doc = load_doc_for_edit(path, create_if_missing=True)
        if any(entry.get("name") == args.name for entry in doc["backends"]):
            raise FleetError(f"backend {args.name!r} already exists; use: set {args.name} <key> <value>")
        entry: dict = {
            "name": args.name,
            "type": args.backend_type,
            "lanes": args.lanes,
            "status": args.status,
        }
        if args.endpoint is not None:
            entry["endpoint"] = args.endpoint
        if args.models:
            entry["models"] = list(args.models)
        if args.notes is not None:
            entry["notes"] = args.notes
        doc["backends"].append(entry)
        validate_and_write(path, doc)
    ruling_part = f" ruling={ruling}" if ruling else ""
    event = f"BACKEND-ADD {args.name} new={sanitize_for_log(entry)}{ruling_part} by {caller.name}"
    return f"added backend {args.name} in {path}\n", event


def check_arguments(args: argparse.Namespace) -> None:
    """Raise FleetError for set and limit arguments that are wrong whatever the registry holds, before a batch runs."""
    if args.command == "set":
        _check_set(args)
    elif args.command == "limit":
        _check_limit(args)


def _check_set(args: argparse.Namespace) -> None:
    key = args.key
    if key == "models" and not args.models:
        raise FleetError("set models requires at least one --model VALUE")
    if key == "load" and (not args.kind or not args.path):
        raise FleetError("set load requires --kind and --path")
    if key in ("models", "load"):
        return
    if key not in SCALAR_KEYS:
        raise FleetError(f"unknown backend key {key!r}; expected one of: {', '.join(SCALAR_KEYS)}, models, load")
    if args.value is None:
        raise FleetError(f"set {key} requires a value")
    if key == "lanes":
        try:
            int(args.value)
        except ValueError as error:
            raise FleetError(f"lanes must be an integer, got {args.value!r}") from error


def _check_limit(args: argparse.Namespace) -> None:
    if args.move is None:
        if not args.fleet_holder:
            raise FleetError("limit requires FLEET N --ruling LOG:N, FLEET --remove, or --move N --from A --to B")
        return
    if not args.from_fleet or not args.to_fleet:
        raise FleetError("limit --move requires --from FLEET and --to FLEET")
    if args.from_fleet == args.to_fleet:
        raise FleetError("--from and --to must be different fleets")
    if args.move < 1:
        raise FleetError("--move must be at least 1")


def _apply_set(entry: dict, args: argparse.Namespace, caller: quartermaster_role.Caller) -> tuple[str, str]:
    key = args.key
    old_val = copy.deepcopy(sanitize_for_log(entry).get(key))
    if key not in ("status", "notes"):
        require_ruling(args.ruling, caller.role != "operator", f"set {args.name} {key}")
    if key == "models":
        entry["models"] = list(args.models)
        return str(old_val), str(entry["models"])
    if key == "load":
        load_obj: dict = {"kind": args.kind, "path": args.path}
        if args.metric is not None:
            load_obj["metric"] = args.metric
        entry["load"] = load_obj
        return str(old_val), str(load_obj)
    entry[key] = int(args.value) if key == "lanes" else args.value
    new_log = "<redacted>" if key == "endpoint" else str(entry[key])
    old_log = "<redacted>" if key == "endpoint" else str(old_val)
    return old_log, new_log


def set_entry(path: Path, args: argparse.Namespace, caller: quartermaster_role.Caller) -> tuple[str, str]:
    """Update one setting on a backend entry; return (output, event_text)."""
    with locked(path):
        doc = load_doc_for_edit(path)
        entry = find_entry(doc["backends"], args.name)
        old_log, new_log = _apply_set(entry, args, caller)
        validate_and_write(path, doc)
    ruling_part = f" ruling={args.ruling}" if args.ruling else ""
    event = f"BACKEND-SET {args.name} {args.key} old={old_log} new={new_log}{ruling_part} by {caller.name}"
    return f"updated {args.name}.{args.key} in {path}\n", event


def unset_entry(path: Path, args: argparse.Namespace, caller: quartermaster_role.Caller) -> tuple[str, str]:
    """Clear an optional key on a backend entry; return (output, event_text)."""
    if args.key not in UNSETTABLE_KEYS:
        raise FleetError(f"cannot unset {args.key!r}; unsettable keys: {', '.join(UNSETTABLE_KEYS)}")
    needs_ruling = caller.role != "operator" and args.key != "notes"
    ruling = require_ruling(args.ruling, needs_ruling, f"unset {args.name} {args.key}")
    with locked(path):
        doc = load_doc_for_edit(path)
        entry = find_entry(doc["backends"], args.name)
        old_val = entry.pop(args.key, None)
        validate_and_write(path, doc)
    ruling_part = f" ruling={ruling}" if ruling else ""
    event = f"BACKEND-UNSET {args.name} {args.key} old={old_val}{ruling_part} by {caller.name}"
    return f"unset {args.name}.{args.key} in {path}\n", event


def _apply_limit_move(entry: dict, args: argparse.Namespace) -> str:
    ruling = require_ruling(args.ruling, True, "limit --move")
    limits = entry.setdefault("lane_limits", [])
    src = next((item for item in limits if item.get("holder") == args.from_fleet), None)
    if src is None or int(src["lanes"]) < args.move:
        have = src["lanes"] if src is not None else 0
        raise FleetError(f"{args.from_fleet} has limit {have} on {args.name}, cannot move {args.move}")
    dst = next((item for item in limits if item.get("holder") == args.to_fleet), None)
    old_src, old_dst = int(src["lanes"]), int(dst["lanes"]) if dst is not None else 0
    src["lanes"] = old_src - args.move
    src["ruling"] = ruling
    if dst is None:
        limits.append({"holder": args.to_fleet, "lanes": args.move, "ruling": ruling})
    else:
        dst["lanes"] = old_dst + args.move
        dst["ruling"] = ruling
    return (f"BACKEND-LIMIT-MOVE {args.name} {args.from_fleet}->{args.to_fleet} delta={args.move} "
            f"old=({old_src},{old_dst}) new=({old_src - args.move},{old_dst + args.move}) ruling={ruling}")


def _apply_limit_edit(entry: dict, args: argparse.Namespace) -> str:
    if args.move is not None:
        return _apply_limit_move(entry, args)
    limits = entry.setdefault("lane_limits", [])
    existing = next((item for item in limits if item.get("holder") == args.fleet_holder), None)
    if args.remove:
        if existing is None:
            raise FleetError(f"{args.fleet_holder} has no limit on {args.name}")
        old_lanes = existing["lanes"]
        limits.remove(existing)
        if not limits:
            entry.pop("lane_limits", None)
        return f"BACKEND-LIMIT-REMOVE {args.name} {args.fleet_holder} old={old_lanes}"
    if args.lanes is None:
        raise FleetError("limit requires an integer N or --remove")
    ruling = require_ruling(args.ruling, True, "limit")
    other_total = sum(int(item["lanes"]) for item in limits if item.get("holder") != args.fleet_holder)
    total_lanes = int(entry["lanes"])
    if other_total + args.lanes > total_lanes:
        raise FleetError(f"lane_limits total {other_total + args.lanes} would exceed {args.name} lanes ({total_lanes})")
    old_lanes = existing["lanes"] if existing is not None else None
    if existing is None:
        limits.append({"holder": args.fleet_holder, "lanes": args.lanes, "ruling": ruling})
    else:
        existing["lanes"] = args.lanes
        existing["ruling"] = ruling
    return f"BACKEND-LIMIT-SET {args.name} {args.fleet_holder} old={old_lanes} new={args.lanes} ruling={ruling}"


def edit_limit(path: Path, args: argparse.Namespace, caller: quartermaster_role.Caller) -> tuple[str, str]:
    """Set, remove, or move per-fleet lane limits atomically; return (output, event_text)."""
    with locked(path):
        doc = load_doc_for_edit(path)
        entry = find_entry(doc["backends"], args.name)
        log_text = _apply_limit_edit(entry, args)
        validate_and_write(path, doc)
    return f"updated limits for {args.name} in {path}\n", f"{log_text} by {caller.name}"


def referencing_agents(backend_name: str, env, home: Path) -> list[str]:
    """Return all <fleet>/<agent> entries across configured fleets that name backend_name."""
    refs: list[str] = []
    for fleet_name, directory in configured_fleets(env, home):
        try:
            pol = PolicyStore(directory).load_valid()
        except FleetError as error:
            raise FleetError(f"cannot check backend references for fleet {fleet_name}: {error}") from error
        for captain in pol.get("captains") or []:
            if not isinstance(captain, dict):
                continue
            entries, error = backends.work_area_entries(env, str(captain.get("work_area", "")))
            if error:
                continue
            for agent_name, agent_entry in entries.items():
                if isinstance(agent_entry, dict) and agent_entry.get("backend") == backend_name:
                    refs.append(f"{fleet_name}/{agent_name}")
    return refs


def remove_entry(path: Path, args: argparse.Namespace, env, home: Path,
                 caller: quartermaster_role.Caller) -> tuple[str, str]:
    """Delete a backend entry if unreferenced by any agent entry; return (output, event_text)."""
    ruling = require_ruling(args.ruling, caller.role != "operator", "remove")
    refs = referencing_agents(args.name, env, home)
    if refs:
        raise FleetError(f"cannot remove backend {args.name!r}: referenced by agents: {', '.join(refs)}")
    with locked(path):
        doc = load_doc_for_edit(path)
        entry = find_entry(doc["backends"], args.name)
        old_snapshot = sanitize_for_log(entry)
        doc["backends"].remove(entry)
        validate_and_write(path, doc)
    ruling_part = f" ruling={ruling}" if ruling else ""
    event = f"BACKEND-REMOVE {args.name} old={old_snapshot}{ruling_part} by {caller.name}"
    return f"removed backend {args.name} from {path}\n", event


def validate_registry(path: Path, fleet: str | None, env, home: Path) -> str:
    """Validate the registry and cross-check configured fleets' agent entries."""
    registry = backends.load_registry(path)
    fleet_list = [(fleet, config_dir(env, home, fleet))] if fleet else configured_fleets(env, home)
    problems: list[str] = []
    for _fleet_name, directory in fleet_list:
        store = PolicyStore(directory)
        if not store.exists():
            continue
        problems.extend(backends.entry_backend_problems(store.load_valid(), registry, path, env))
    if problems:
        raise FleetError("; ".join(problems))
    return f"backend registry OK: {path}\n"
