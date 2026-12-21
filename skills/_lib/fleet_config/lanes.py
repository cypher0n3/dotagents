"""Folder-derived lanes and checks for the approved peer agents draft."""

from . import names
from .layout import FleetConfigError


def lane_for(config, name: str) -> str | None:
    """Return the lane captured while discovering the agent's name component."""
    folder = config.lane_dir(name)
    if folder is None:
        return None
    lane = folder.name[1:].casefold()
    names.require_name(lane)
    return lane


def derived_entries(config) -> dict:
    """Add absent lane keys from folders without replacing configured values."""
    entries = {name: dict(entry) for name, entry in config.entries.items()}
    by_name = {name.casefold(): home for name, home in config.agents()}
    for name, entry in entries.items():
        home = by_name.get(name.casefold())
        if home is None:
            continue
        lane = lane_for(config, name)
        declared = entry.get("lane")
        if declared and declared.casefold() != lane:
            raise FleetConfigError(f"agent {name!r}: lane {declared!r} does not match folder {home}")
        if lane:
            entry.setdefault("lane", lane)
    return entries


def problems(config, entries: dict, check_folders: bool = True, *, allow_missing_root: bool = False,
             missing_ok: bool = False, unmapped_ok: bool = False) -> list[str]:
    """Report folder/map mismatches, name clashes, and inconsistent lane membership.

    missing_ok skips a known agent's missing home, which a dry run of Missing Inboxes has already noted.
    unmapped_ok skips a folder with no map entry, which the agent check reports as a difference instead.
    """
    homes_required = check_folders and not missing_ok
    found = {name.casefold(): home for name, home in config.agents()}
    known = {name.casefold(): name for name in entries}
    errors = []
    members: dict[str, list[dict]] = {}
    for name, entry in entries.items():
        effective, entry_errors = _entry_problems(config, name, entry, found.get(name.casefold()), homes_required)
        errors.extend(entry_errors)
        if effective:
            members.setdefault(effective, []).append(entry)
    errors.extend(_group_problems(config, members, known, allow_missing_root=allow_missing_root))
    for name, home in found.items():
        if name not in known and check_folders and not unmapped_ok:
            errors.append(f"folder {home}: agent {name!r} has no map entry")
    return errors


def _entry_problems(config, name: str, entry: dict, home, homes_required: bool) -> tuple[str | None, list[str]]:
    """Return the lane one entry belongs to, if any, and its folder problems."""
    errors = []
    names.require_name(name)
    actual = lane_for(config, name) if home else None
    declared = entry.get("lane")
    if declared:
        names.require_name(declared)
    if declared and declared.casefold() != actual and (home is not None or homes_required):
        errors.append(f"agent {name!r}: lane {declared!r} does not match folder {home}")
    if home is None and homes_required:
        errors.append(f"agent {name!r}: folder is missing")
    return actual or (declared.casefold() if declared and home is None and not homes_required else None), errors


def _group_problems(config, members: dict, known: dict, *, allow_missing_root: bool = False) -> list[str]:
    """Validate lane names and the role and dispatcher shared by their peers."""
    errors = []
    root = config.root_dir()
    try:
        folders = list(root.iterdir())
    except OSError as error:
        if not (allow_missing_root and isinstance(error, FileNotFoundError)):
            raise FleetConfigError(f"cannot read configured agent root {root}: {error.strerror}") from error
        folders = []
    for folder in folders:
        if folder.is_dir() and folder.name.startswith("+"):
            lane = folder.name[1:].casefold()
            names.require_name(lane)
            members.setdefault(lane, [])
            errors.extend(f"nested lane folder {child} is not allowed" for child in folder.iterdir()
                          if child.is_dir() and child.name.startswith("+"))
    for lane, peers in members.items():
        if lane.casefold() in known:
            errors.append(f"lane {lane!r} conflicts with agent {known[lane.casefold()]!r}")
        for key in ("captain", "role"):
            values = {str(entry.get(key, "")).casefold() if key == "captain" else entry.get(key) for entry in peers}
            if len(values) > 1:
                errors.append(f"lane {lane!r}: peers must share the same {key}")
    return errors


def message_agent(config, name: str) -> str:
    """Resolve an agent address, refusing a lane with its peers listed."""
    members = [key for key, entry in config.entries.items() if str(entry.get("lane", "")).casefold() == name.casefold()]
    if members:
        raise FleetConfigError(f"lane {name!r} is not a message address; agents: {', '.join(members)}")
    key = names.unique_named(config.entries, name)
    if key is not None:
        return key
    raise FleetConfigError(f"unknown agent {name!r}; known: {', '.join(config.entries)}")
