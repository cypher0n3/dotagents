"""Register detected persistent Herdr agents in the selected fleet configuration."""

from __future__ import annotations

import importlib
import io
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from . import lanes, names
from .layout import FleetConfigError
from .loader import FleetConfig, check_document, fleet_terms, load

locked_file = importlib.import_module("locked_file")
yaml_lite = importlib.import_module("yaml_lite")


def ephemeral(name: str, kind: str) -> bool:
    """Match the actual kind followed by a nonempty lowercase unit token, ignoring case."""
    return bool(kind and re.fullmatch(re.escape(kind) + r"-[a-z0-9][a-z0-9_-]*", name, re.IGNORECASE | re.ASCII))


def candidates(rows: Iterable[Mapping], workspaces: set[str]) -> dict[str, dict]:
    """Validate scoped live names and return persistent candidates, refusing ambiguous names."""
    found = {}
    folded = {}
    for row in rows:
        workspace = str(row.get("workspace_id") or row.get("workspace") or
                        str(row.get("pane_id", "")).split(":", 1)[0])
        name = str(row.get("name") or "")
        if not name or not workspace or workspace not in workspaces:
            continue
        previous = folded.setdefault(name.casefold(), name)
        if previous != name:
            raise FleetConfigError(f"detected agent names differ only in case: {previous}, {name}")
        session = row.get("agent_session") or {}
        kind = str(row.get("agent") or session.get("agent") or "")
        if not kind:
            raise FleetConfigError(f"detected agent {name!r} has no herdr kind")
        if ephemeral(name, kind):
            continue
        names.require_name(name)
        found[name] = {"purpose": f"Detected {kind} agent.", "kind": kind, "lifetime": "persistent"}
    return found


def _reload(config: FleetConfig) -> FleetConfig:
    env = {"FLEET_MONITOR_FLEET": config.fleet_name} if config.fleet_name else {}
    return load(env, config.require_work_root(), flag=str(config.project_path), work_root=config.work_root)


def register(config: FleetConfig, rows: Iterable[Mapping], workspaces: set[str], notes: TextIO | None = None,
             *, dry_run: bool = False) -> FleetConfig:
    """Add unlisted persistent agents under the selected file's lock, retaining every other fleet."""
    if config.project_path is None or not workspaces:
        return config
    known = {name.casefold() for name in config.entries}
    found = {name: entry for name, entry in candidates(rows, workspaces).items() if name.casefold() not in known}
    if not found:
        return config
    stream = notes if notes is not None else sys.stderr
    if dry_run:
        _validate_additions(config, {**config.entries, **found}, list(found))
        for name in found:
            print(f"Note: would add detected agent {name}", file=stream)
        return config
    with locked_file.locked(config.project_path):
        current = _reload(config)
        added = _write_additions(current, found)
    if not added:
        return current
    current = _reload(current)
    for name in added:
        print(f"Note: added detected agent {name}", file=stream)
        current.ensure_inbox(name, stream, create_home=True)
    return current


def _write_additions(config: FleetConfig, found: dict[str, dict]) -> list[str]:
    """Validate every planned path before changing the selected file; the caller holds its lock."""
    path = config.project_path
    container = yaml_lite.load(path)
    if container is None:
        container = yaml_lite.CommentedMap()
    fleet_terms.config(container)
    document = container["fleets"][config.fleet_name] if config.fleet_name else container
    entries = document.setdefault("agents", {})
    known = {name.casefold() for name in entries}
    added = [name for name in found if name.casefold() not in known]
    if not added:
        return []
    entries.update({name: found[name] for name in added})
    _validate_additions(config, dict(entries), added)
    yaml_lite.dump_checked(container, Path(path))
    return added


def _validate_additions(config: FleetConfig, entries: dict, added: list[str]) -> None:
    """Run identical map, lane, and path validation for dry runs and actual additions."""
    check_document(config.project_path, {"agents": entries, "roles": config.roles}, config.work_root)
    planned = replace(config, entries=entries)
    problems = lanes.problems(planned, entries, check_folders=False, allow_missing_root=True)
    if problems:
        raise FleetConfigError("; ".join(problems))
    for name in added:
        planned.ensure_inbox(name, io.StringIO(), dry_run=True, create_home=True)
