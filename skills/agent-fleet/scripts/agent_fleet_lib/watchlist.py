"""The hang watch list keyed by captain, with a backup before every edit (R-FLEET-034, quartermaster interfaces)."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from fleet_config import unique_named

from . import yaml_lite
from .errors import FleetError
from .lockfile import locked, prune_backups
from .names import NAME_PATTERN, is_safe_name
from .tools import FLEET_MONITOR_POLICY
from .yamlio import atomic_write, dump_file, load_mapping, load_yaml, plain


@dataclass(frozen=True)
class WatchEdit:
    """One hang watch edit: add or remove name under captain."""

    action: str
    captain: str
    name: str
    now: datetime
    keep: int = 10
    known_captains: frozenset[str] | None = None


# A seat herdr shows without a name is watched by its pane ID, such as pane:wJ:p6.
PANE_ENTRY = re.compile(r"pane:[A-Za-z0-9_-]+(:[A-Za-z0-9_-]+)*")
ENTRY_RULE = f"a name matching {NAME_PATTERN.pattern} or pane:<pane id>"


def is_watch_entry(entry: str) -> bool:
    """Return whether entry is an agent name or a pane:<pane id> entry."""
    return is_safe_name(entry.lower()) or bool(PANE_ENTRY.fullmatch(entry))


def entry_key(name: str) -> str:
    """Fold an agent name while preserving an opaque pane watch entry."""
    return name if name.startswith("pane:") else name.casefold()


def entries_for(watch: dict[str, list[str]], captain: str) -> list[str]:
    """Return a captain's watched entries without regard to its name's spelling."""
    key = unique_named(watch, captain, error=FleetError)
    return watch[key] if key is not None else []


def _case_clashes(names: list[str], label: str) -> list[str]:
    seen: dict[str, str] = {}
    errors = []
    for name in names:
        previous = seen.setdefault(entry_key(name), name)
        if previous != name:
            errors.append(f"{label}: names differ only in case: {previous} and {name}")
    return errors


def require_watch_entry(entry: str) -> str:
    """Return entry, or raise FleetError when it is neither an agent name nor a pane:<pane id> entry."""
    if not is_watch_entry(entry):
        raise FleetError(f"agent {entry!r} must be {ENTRY_RULE}")
    return entry


def watch_errors(document: object) -> list[str]:
    """Return every way document breaks the watch list format: captain names mapping to unique agent names."""
    if not isinstance(document, dict):
        return ["the hang watch list must be a mapping of captain to agent names"]
    errors = _case_clashes([str(captain) for captain in document], "captains")
    for captain, names in document.items():
        if not is_safe_name(str(captain).lower()):
            errors.append(f"captain {captain!r} must match {NAME_PATTERN.pattern}")
        if not isinstance(names, list) or not all(isinstance(name, str) and is_watch_entry(name) for name in names):
            errors.append(f"{captain}: agents must be a list of entries, each {ENTRY_RULE}")
        elif len(set(names)) != len(names):
            errors.append(f"{captain}: agent names must be unique")
        else:
            errors.extend(_case_clashes(names, str(captain)))
    return errors


def load_watch(path: Path, *, reader: Callable[[Path], object] = load_yaml) -> dict[str, list[str]]:
    """Return the validated watch list; a missing file is an empty list."""
    if not path.is_file():
        return {}
    document = plain(load_mapping(path, reader=reader))
    errors = watch_errors(document)
    if errors:
        raise FleetError(f"invalid hang watch list {path}: " + "; ".join(errors))
    return cast(dict[str, list[str]], document)


def backup(path: Path, now: datetime, tag: str) -> Path | None:
    """Copy path to <path>.bak-<UTC timestamp>-<tag> and return the copy, or None when path does not exist."""
    if not path.is_file():
        return None
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = path.with_name(f"{path.name}.bak-{stamp}-{tag.replace(':', '_')}")
    shutil.copy2(path, target)
    return target


def _edited(watch: dict[str, list[str]], action: str, captain: str, name: str) -> dict[str, list[str]] | None:
    """Return the list after the edit, or None when the edit changes nothing."""
    captain = unique_named(watch, captain, error=FleetError) or captain
    names = list(watch.get(captain, []))
    wanted = entry_key(name)
    if any(entry_key(value) == wanted for value in names) == (action == "add"):
        return None
    kept = [value for value in names if entry_key(value) != wanted]
    updated = {**watch, captain: [*names, name] if action == "add" else kept}
    return {key: value for key, value in updated.items() if value}


def edit_watch(path: Path, edit: WatchEdit) -> dict[str, list[str]]:
    """Add or remove one agent under one captain: lock, back up, validate, rename into place, and prune backups."""
    with locked(path):
        watch = load_watch(path)
        if edit.known_captains is not None and edit.captain.casefold() not in {
                name.casefold() for name in edit.known_captains}:
            raise FleetError(f"captain {edit.captain!r} is not in the policy's captains list")
        updated = _edited(watch, edit.action, edit.captain, edit.name)
        if updated is None:
            return watch
        errors = watch_errors(updated)
        if errors:
            raise FleetError("refusing hang watch edit: " + "; ".join(errors))
        backup(path, edit.now, f"{edit.action}-{edit.captain}-{edit.name}")
        text = dump_file(updated, FLEET_MONITOR_POLICY) if updated else yaml_lite.stamp("", FLEET_MONITOR_POLICY)
        atomic_write(path, text)
        prune_backups(path, edit.keep)
        return updated
