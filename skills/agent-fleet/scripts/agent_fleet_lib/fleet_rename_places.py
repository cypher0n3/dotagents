"""Every live place that holds a fleet's name, as rename steps (spec: docs/specs/fleet-rename.md, Places).

A step finds what is left to change each time it is planned, so a repeated or resumed rename changes nothing twice.
"""

from __future__ import annotations

import os
import plistlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any
from xml.parsers.expat import ExpatError

from fleet_config import config_places, rename_key

from . import (armada_policy, backend_ops, backend_seats, backends, budget_records, config_paths, paths, temp_agents,
               unit_move, yaml_lite)
from .errors import FleetError
from .lockfile import locked
from .policy import PolicyStore
from .tools import FLEET_AGENTS, FLEET_BACKENDS
from .yamlio import load_mapping, write_checked


@dataclass(frozen=True)
class Step:
    """One change: the place it is in, what changes there, and the call that makes it."""

    place: str
    change: str
    run: Callable[[], object]

    @property
    def text(self) -> str:
        """Return the step as the plan and the event log show it."""
        return f"{self.place}: {self.change}"


@dataclass(frozen=True)
class Member:
    """One configured fleet: its name, folder, and validated policy."""

    name: str
    directory: Path
    policy: dict

    def work_roots(self) -> list[Path]:
        """Return the work area of each captain, or of the admiral acting as one."""
        return [Path(captain["work_area"]) for captain in armada_policy.captains(self.policy)]


@dataclass(frozen=True)
class World:
    """The host's fleets and configuration files, read once, and the names to change."""

    io: Any
    old: str
    new: str
    fleets: tuple[Member, ...]
    files: dict[Path, dict]

    @property
    def own(self) -> Member | None:
        """Return the renamed fleet under the name its folder has now."""
        return next((fleet for fleet in self.fleets if fleet.name in (self.old, self.new)), None)

    def reversed(self) -> World:
        """Return the same host with the names swapped, to find each use of the new name."""
        return World(self.io, self.new, self.old, self.fleets, self.files)

    def policy_folders(self, name: str) -> list[Path]:
        """Return the fleet's policy folders that exist, at the current path and the one before it."""
        roots = (paths.config_root(self.io.env, self.io.home), paths.old_config_root(self.io.env, self.io.home))
        return [root / name for root in roots if os.path.lexists(root / name)]

    def new_folder(self) -> Path:
        """Return the policy folder of the new name."""
        return paths.config_root(self.io.env, self.io.home) / self.new

    def state(self, name: str) -> Path:
        """Return the state folder of a name."""
        return paths.state_dir(self.io.env, self.io.home, name)

    def moved(self, text: str) -> str:
        """Return a path inside a moved folder at its new place, and any other text unchanged."""
        relative = f"{self.state(self.old).parent.name}/{self.old}"
        if text == relative or text.startswith(relative + "/"):
            return f"{self.state(self.new).parent.name}/{self.new}{text[len(relative):]}"
        path = Path(os.path.expanduser(text))
        for root in (paths.config_root(self.io.env, self.io.home), paths.old_config_root(self.io.env, self.io.home)):
            if path.is_relative_to(root / self.old):
                return str(self.new_folder() / path.relative_to(root / self.old))
        if path.is_relative_to(self.state(self.old)):
            return str(self.state(self.new) / path.relative_to(self.state(self.old)))
        return text


def gather(io, old: str, new: str) -> World:
    """Read every fleet policy and configuration file of the host; an unreadable one stops the rename."""
    fleets = tuple(Member(name, directory, PolicyStore(directory).load_valid())
                   for name, directory in paths.configured_fleets(io.env, io.home))
    files = {path: load_mapping(path) for path in _config_files(io, fleets)}
    return World(io, old, new, fleets, files)


def _config_files(io, fleets: tuple[Member, ...]) -> list[Path]:
    roots = [root for fleet in fleets for root in fleet.work_roots()]
    if io.env.get("AGENT_WORK_ROOT"):
        roots.append(Path(io.env["AGENT_WORK_ROOT"]).expanduser())
    roots.extend(root for root in (io.cwd, *io.cwd.parents) if config_places(io.env, root).tracked)
    found = [path for root in [io.cwd, *roots] for path in _places(io, root)]
    if io.env.get("AGENT_FLEET_CONFIG"):
        found.append(Path(io.env["AGENT_FLEET_CONFIG"]).expanduser())
    return list(dict.fromkeys(path.resolve() for path in found))


def _places(io, root: Path) -> tuple[Path, ...]:
    places = config_places(io.env, root)
    return (*places.user, *places.tracked)


def exists(world: World) -> bool:
    """Return whether any folder or configuration entry belongs to the old name."""
    if world.policy_folders(world.old) or os.path.lexists(world.state(world.old)):
        return True
    return any(world.old in (document.get("fleets") or {}) or document.get("fleet") == world.old
               for document in world.files.values())


def steps(world: World) -> list[Step]:
    """Return what is left to change, in the order it is changed: the folders first, then what names them."""
    return [*_folder_steps(world), *_plist_steps(world), *_policy_steps(world), *_registry_steps(world),
            *_config_steps(world), *_row_steps(world), *_budget_steps(world)]


def _folder_steps(world: World) -> Iterator[Step]:
    state = world.state(world.old)
    if os.path.lexists(state):
        yield _move("state folder", state, world.state(world.new))
    for folder in world.policy_folders(world.old):
        yield _move("policy folder", folder, world.new_folder())


def _move(label: str, source: Path, target: Path) -> Step:
    def run() -> None:
        if os.path.lexists(target):
            raise FleetError(f"{target} already exists")
        target.parent.mkdir(parents=True, exist_ok=True)
        config_paths.relocate(source, target)

    return Step(f"{label} {source}", f"move to {target}", run)


def _plist_steps(world: World) -> Iterator[Step]:
    for folder in [*world.policy_folders(world.old), *world.policy_folders(world.new)]:
        for plist in sorted((folder / unit_move.LAUNCHD_FOLDER).glob(f"*.{world.old}.plist")):
            job = plist.name.removesuffix(f".{world.old}.plist")
            target = world.new_folder() / unit_move.LAUNCHD_FOLDER / f"{job}.{world.new}.plist"
            _read_plist(plist)
            yield Step(f"launchd plist {plist.name}", f"rename to {target.name}, with its label, fleet, and paths",
                       lambda source=target.with_name(plist.name), target=target: _rewrite_plist(world, source,
                                                                                                 target))


def _read_plist(path: Path) -> tuple[dict, plistlib.PlistFormat]:
    try:
        raw = path.read_bytes()
        data = plistlib.loads(raw)
    except (OSError, ValueError, plistlib.InvalidFileException, ExpatError) as error:
        raise FleetError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise FleetError(f"{path} must hold a property list dictionary")
    return data, plistlib.PlistFormat.FMT_BINARY if raw.startswith(b"bplist") else plistlib.PlistFormat.FMT_XML


def _rewrite_plist(world: World, source: Path, target: Path) -> None:
    """Write the changed plist under its new name, then remove the old file."""
    data, form = _read_plist(source)
    data["Label"] = target.name.removesuffix(".plist")
    arguments = data.get("ProgramArguments") or []
    data["ProgramArguments"] = [_argument(world, arguments[index - 1] if index else "", word)
                                for index, word in enumerate(arguments)]
    variables = data.get("EnvironmentVariables") or {}
    if variables.get("FLEET_MONITOR_FLEET") == world.old:
        variables["FLEET_MONITOR_FLEET"] = world.new
    _rewrite_paths(data, world, "", [])
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_bytes(plistlib.dumps(data, fmt=form, sort_keys=False))
    os.replace(temporary, target)
    source.unlink()


def _argument(world: World, before: str, word: str) -> str:
    if before == "--fleet" and word == world.old:
        return world.new
    return f"--fleet={world.new}" if word == f"--fleet={world.old}" else word


def _rewrite_paths(node: object, world: World, where: str, changed: list[str]) -> None:
    """Change each string in node that is a path inside a moved folder, and record its dotted key in changed."""
    if not isinstance(node, (dict, list)):
        return
    for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
        name = f"{where}.{key}" if where else str(key)
        if not isinstance(value, str):
            _rewrite_paths(value, world, name, changed)
        elif world.moved(value) != value:
            node[key] = world.moved(value)
            changed.append(name)


def _is_holder(world: World) -> bool:
    """Return whether backend limits held by the fleet's name are the fleet's, not a host's of the same name."""
    holders = ((world.own.policy if world.own else {}).get("backends") or {}).get("holders")
    return not holders or world.old in holders or world.new in holders


def _rewrite_policy(policy: dict, world: World) -> list[str]:
    """Change the fleet's name in one policy; return the keys changed."""
    changed: list[str] = []
    _rewrite_paths(policy, world, "", changed)
    holders = (policy.get("backends") or {}).get("holders") or []
    if _is_holder(world) and world.old in holders:
        holders[holders.index(world.old)] = world.new
        changed.append("backends.holders")
    return changed


def _policy_steps(world: World) -> Iterator[Step]:
    for fleet in world.fleets:
        changed = _rewrite_policy(PolicyStore(fleet.directory).load(), world)
        directory = world.new_folder() if fleet is world.own else fleet.directory
        if changed:
            yield Step(f"policy of fleet {fleet.name}", f"change {', '.join(changed)}",
                       lambda directory=directory: PolicyStore(directory).edit(
                           lambda policy: _rewrite_policy(policy, world)))


def _rename_holders(document: dict, world: World) -> list[str]:
    """Change the holder of each limit the fleet has; return the backends changed."""
    changed = []
    for backend in document["backends"]:
        for limit in backend.get("lane_limits") or []:
            if limit.get("holder") == world.old:
                limit["holder"] = world.new
                changed.append(str(backend.get("name")))
    return changed


def _registry_steps(world: World) -> Iterator[Step]:
    if not _is_holder(world):
        return
    registries = [backends.default_registry_path(world.io.env, world.io.home)]
    registries.extend(backends.registry_path(fleet.policy, world.io.env, world.io.home) for fleet in world.fleets)
    for path in dict.fromkeys(_current(path, world) for path in registries):
        changed = _rename_holders(backend_ops.load_doc_for_edit(path), world) if path.is_file() else []
        if changed:
            yield Step(f"backend registry {path}", f"change the lane_limits holder of {', '.join(changed)}",
                       lambda path=Path(world.moved(str(path))): _rewrite_registry(path, world))


def _current(path: Path, world: World) -> Path:
    """Return where a registry is now: a stopped rename may have moved it before the policy that names it changed."""
    places = (path, Path(world.moved(str(path))), Path(world.reversed().moved(str(path))))
    return next((place for place in places if place.is_file()), path)


def _rewrite_registry(path: Path, world: World) -> None:
    with locked(path):
        document = backend_ops.load_doc_for_edit(path)
        _rename_holders(document, world)
        backend_ops.validate_and_write(path, document)


def _rewrite_config(document: dict, world: World, where: str = "") -> list[str]:
    """Change the fleet's key, its fleet setting, and its relay addresses; return the keys changed."""
    changed = []
    fleets = document.get("fleets")
    if isinstance(fleets, dict):
        for name, entry in fleets.items():
            changed.extend(_rewrite_config(entry, world, f"fleets.{name}.") if isinstance(entry, dict) else [])
        if world.old in fleets:
            rename_key(fleets, world.old, world.new)
            changed.append(f"fleets.{world.old}")
    if document.get("fleet") == world.old:
        document["fleet"] = world.new
        changed.append(f"{where}fleet")
    relays = document.get("relays") or []
    for index, address in enumerate(relays):
        name, _, fleet = str(address).partition("@")
        if fleet.casefold() == world.old:
            relays[index] = f"{name}@{world.new}"
            changed.append(f"{where}relays {address}")
    return changed


def _config_steps(world: World) -> Iterator[Step]:
    for path in world.files:
        changed = _rewrite_config(load_mapping(path), world)
        if changed:
            yield Step(f"configuration {path}", f"change {', '.join(changed)}",
                       lambda path=path: _rewrite_file(path, lambda document: _rewrite_config(document, world),
                                                       FLEET_AGENTS))


def _rewrite_file(path: Path, change: Callable[[dict], object], tool: yaml_lite.Tool) -> None:
    with locked(path):
        document = load_mapping(path)
        change(document)
        write_checked(path, document, tool)


def _rename_rows(document: dict, world: World) -> int:
    rows = [row for row in document.get("seats") or [] if isinstance(row, dict) and row.get("fleet") == world.old]
    for row in rows:
        row["fleet"] = world.new
    return len(rows)


def _row_steps(world: World) -> Iterator[Step]:
    for record, tool in ((backend_seats, FLEET_BACKENDS), (temp_agents, FLEET_AGENTS)):
        path = record.record_path(world.io.env, world.io.home)
        count = _rename_rows(load_mapping(path), world) if path.is_file() else 0
        if count:
            yield Step(f"seat record {path}", f"change fleet in {count} rows",
                       lambda path=path, tool=tool: _rewrite_file(
                           path, lambda document: _rename_rows(document, world), tool))


def _budget_steps(world: World) -> Iterator[Step]:
    now = datetime.fromtimestamp(world.io.now(), timezone.utc).replace(microsecond=0)
    path = budget_records.state_directory(world.io.env, world.io.home) / "budget-records.yaml"
    # Planning reads the records more than once, so only the write reports a repair.
    planned = budget_records.Store(path, StringIO()).load(dry_run=True)
    scoped = budget_records.scoped_to(planned, now, world.old)
    if scoped:
        yield Step(f"budget records {path}", f"supersede {', '.join(record['id'] for record in scoped)}",
                   lambda: budget_records.Store(path, world.io.err).rename_fleet(world.old, world.new, now))
