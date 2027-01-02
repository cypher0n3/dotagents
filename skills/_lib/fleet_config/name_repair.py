"""Replace at signs in configured names without collisions or partial writes."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import TextIO

from . import names
from .tool import CONFIG_TOOL
from .layout import FleetConfigError

locked_file = importlib.import_module("locked_file")
yaml_lite = importlib.import_module("yaml_lite")


def rename_key(mapping: dict, old: str, new: str) -> None:
    """Rename one key of a loaded mapping in place, keeping the key order and each key's comments."""
    if old == new:
        return
    entries = getattr(mapping, "yaml_entries", {})
    keys = list(mapping)
    for key in keys[keys.index(old):]:
        entry = entries.get(key)
        name = new if key == old else key
        mapping[name] = mapping.pop(key)
        if entry is not None:
            if key == old:
                entry.key_text = None
            entries[name] = entry


def _rename_keys(mapping: dict, label: str, changes: list[str]) -> None:
    """Plan and apply a mapping rename in memory, preserving per-key comments."""
    if not any("@" in str(key) for key in mapping):
        return
    renamed = {}
    for old in mapping:
        new = str(old).replace("@", "_")
        folded = new.casefold()
        if folded in renamed:
            raise FleetConfigError(f"{label} name repair collision: {renamed[folded]!r}, {old!r} become {new!r}")
        renamed[folded] = old
        if new != old:
            names.require_name(new)
            if label == "agent":
                names.require_agent_name(new)
            changes.append(f"renamed {label} {old!r} to {new!r}")
    for old in list(mapping):
        rename_key(mapping, old, str(old).replace("@", "_"))


def _document(document: dict, changes: list[str]) -> None:
    """Repair one fleet's agent keys, their dispatcher references, and its fleet override."""
    agents = document.get("agents")
    if isinstance(agents, dict):
        _rename_keys(agents, "agent", changes)
        for entry in agents.values():
            if not isinstance(entry, dict):
                continue
            for key in ("captain", "lead"):
                if isinstance(entry.get(key), str):
                    entry[key] = entry[key].replace("@", "_")
    fleet = document.get("fleet")
    if isinstance(fleet, str) and "@" in fleet:
        fixed = fleet.replace("@", "_")
        names.require_name(fixed)
        document["fleet"] = fixed
        changes.append(f"renamed fleet {fleet!r} to {fixed!r}")


def _repair(path: Path) -> tuple[dict, list[str]]:
    """Read the full file and plan all changes before any write."""
    document = yaml_lite.load(path)
    if not isinstance(document, dict):
        return document, []
    changes: list[str] = []
    fleets = document.get("fleets")
    if isinstance(fleets, dict):
        _rename_keys(fleets, "fleet", changes)
        for entry in fleets.values():
            if isinstance(entry, dict):
                _document(entry, changes)
    else:
        _document(document, changes)
    return document, changes


def _apply(path: Path, notes: TextIO, *, dry_run: bool = False) -> None:
    """Repair configured names atomically, or report proposed renames without creating even a lock."""
    _data, changes = _repair(path)
    if not changes:
        return
    if not dry_run:
        with locked_file.locked(path) as locked_path:
            data, changes = _repair(locked_path)
            if changes:
                yaml_lite.dump_checked(data, locked_path, CONFIG_TOOL)
    for change in changes:
        wording = "would rename " + change.removeprefix("renamed ") if dry_run else change
        print(f"Note: {wording}", file=notes)


def repair_names(path: Path, notes: TextIO, *, dry_run: bool = False) -> None:
    """Report file and YAML failures as configuration errors without changing the source."""
    try:
        _apply(path, notes, dry_run=dry_run)
    except (OSError, yaml_lite.YamlLiteError) as error:
        raise FleetConfigError(f"cannot repair {path}: invalid YAML or file error: {error}") from error
