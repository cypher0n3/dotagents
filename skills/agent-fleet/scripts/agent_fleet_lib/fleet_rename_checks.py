"""Whether a fleet is stopped, and what the operator does after its rename (spec: docs/specs/fleet-rename.md, Checks
and Records and Output). Every scheduler and herdr call here only reads."""

from __future__ import annotations

import contextlib
import os
import platform
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from . import (armada_policy, captain_spaces, config_paths, fleet_monitor, fleet_scope, fleet_units, kinds, lane_entry,
               locked_file, seat_watch, units)
from .errors import FleetError
from .fleet_rename_places import Member, World
from .herdr import Herdr, Seat, subprocess_runner
from .lockfile import single_instance
from .policy import PolicyStore
from .unit_move import LAUNCHD_FOLDER
from .watchlist import entry_key, load_watch

LOCKS = {fleet_monitor.INSTANCE_LOCK: "fleet-monitor daemon", seat_watch.INSTANCE_LOCK: "seat watch"}


@contextlib.contextmanager
def instances_held(world: World) -> Iterator[None]:
    """Hold every instance lock the fleet has under either name, so neither tool runs or starts until the end."""
    with contextlib.ExitStack() as stack:
        for name in (world.old, world.new):
            for lock, tool in LOCKS.items():
                path = world.state(name) / lock
                if locked_file.lock_path(path).exists():
                    stack.enter_context(single_instance(path, lambda _reason, tool=tool, name=name: FleetError(
                        f"the {tool} of fleet {name} is running; stop it first")))
        yield


def unit_jobs(world: World) -> fleet_units.FleetJobs:
    """Return the fleet's scheduler jobs, or refuse, naming the command that stops each one still up."""
    system, run = _scheduler(world.io)
    jobs = fleet_units.fleet_jobs(system, run, world.old)
    up = [*jobs.up, *fleet_units.fleet_jobs(system, run, world.new).up]
    if up:
        raise FleetError(f"fleet {world.old} still has units running: {', '.join(up)}; stop them first: "
                         f"{'; '.join(fleet_units.stop_command(system, job) for job in up)}")
    return jobs


def _scheduler(io) -> tuple[str, units.Runner]:
    return io.system or platform.system(), io.units_run or units.real_runner


@dataclass(frozen=True)
class _Reach:
    """The names, workspaces, and watched panes that belong to one or more fleets."""

    names: frozenset[str]
    workspaces: frozenset[str]
    panes: frozenset[str]


def check_seats(world: World) -> None:
    """Refuse while herdr lists a live agent of the fleet, or cannot be read."""
    spaces = captain_spaces.Rows(Herdr(world.io.herdr_run or subprocess_runner).workspaces)
    notes = captain_spaces.Notes()
    ours, others = _reaches(world, spaces, notes)
    if notes.unreadable or notes.conflicts:
        raise FleetError(f"cannot confirm fleet {world.old} is stopped: {'; '.join(dict.fromkeys(notes))}")
    live = lane_entry.live_seats(world.io, _kinds(world), f"fleet {world.old}")
    running = [seat for seat in live if _belongs(seat, ours, others)]
    if running:
        listed = ", ".join(f"{seat.name or 'unnamed agent'} in pane {seat.pane}" for seat in running)
        raise FleetError(f"fleet {world.old} still has running agents: {listed}; stop each one first with "
                         "fleet_agents.py agent stop NAME")


def _belongs(seat: Seat, ours: _Reach, others: _Reach) -> bool:
    """Return whether the seat is the fleet's: by name, unless it runs in another fleet's workspace, or by place,
    unless only another fleet has its name."""
    name = seat.name.casefold()
    here = seat.workspace in ours.workspaces
    if name in ours.names:
        return here or seat.workspace not in others.workspaces
    return (here or fleet_scope.pane_entry(seat) in ours.panes) and name not in others.names


def _reaches(world: World, spaces: captain_spaces.Rows, notes: captain_spaces.Notes) -> tuple[_Reach, _Reach]:
    """Return what belongs to the renamed fleet and to the others.

    A configuration file that names no fleet is the fleet's unless it is another fleet's tracked file; the per-user
    file serves every fleet.
    """
    own = [fleet for fleet in world.fleets if fleet is world.own]
    rest = [fleet for fleet in world.fleets if fleet is not world.own]
    shared = {config_paths.folder(world.io.env, world.io.home).resolve()}
    ours = _own_files(world)
    theirs = shared | {root.resolve() / "agents" for fleet in rest for root in fleet.work_roots()}
    return (_reach(world, own, {world.old, world.new}, ours, spaces=spaces, notes=notes),
            _reach(world, rest, {fleet.name for fleet in rest}, theirs, spaces=spaces, notes=notes))


def _own_files(world: World) -> set[Path]:
    """Return the folders whose unnamed configuration file is the renamed fleet's."""
    roots = {fleet.name: {root.resolve() / "agents" for root in fleet.work_roots()} for fleet in world.fleets}
    own = roots.pop(world.own.name) if world.own else set()
    return ({path.parent for path in world.files} - {folder for folders in roots.values() for folder in folders}) | own


def _reach(world: World, fleets: list[Member], owned: set[str], folders: set[Path], *,
           spaces: captain_spaces.Rows, notes: captain_spaces.Notes) -> _Reach:
    names, workspaces, panes = set(), set(), set()
    for fleet in fleets:
        names.update(name.casefold() for name in fleet_scope.reserved_names(fleet.policy))
        for watched in load_watch(PolicyStore(fleet.directory).hang_watch_path(fleet.policy)).values():
            panes.update(entry for entry in watched if entry.startswith("pane:"))
            names.update(entry_key(entry) for entry in watched if not entry.startswith("pane:"))
        captains = armada_policy.captains(fleet.policy)
        workers = captain_spaces.watched(captains, spaces, notes)
        for captain in captains:
            workspaces.update((captain["workspace_id"], *workers[captain["name"]]))
    for path, document in world.files.items():
        for section in _sections(path, document, owned, folders):
            names.update(str(name).casefold() for name in section.get("agents") or {})
    return _Reach(frozenset(names), frozenset(workspaces), frozenset(panes))


def _sections(path: Path, document: dict, owned: set[str], folders: set[Path]) -> list[dict]:
    """Return the parts of a configuration file that belong to the owned fleets."""
    if "fleets" in document:
        return [entry for name, entry in document["fleets"].items() if name in owned and isinstance(entry, dict)]
    named = document.get("fleet")
    return [document] if (named in owned if named else path.parent in folders) else []


def _kinds(world: World) -> dict:
    """Return the built-in kinds with the renamed fleet's configured kinds, which name each kind's state field."""
    override: dict = {}
    for path, document in world.files.items():
        for section in _sections(path, document, {world.old, world.new}, _own_files(world)):
            override.update(section.get("kinds") or {})
    return kinds.load_kinds(override)


def by_hand(world: World, jobs: fleet_units.FleetJobs) -> list[str]:
    """Return what no tool does for the operator, for this host."""
    return [*_unit_lines(world, jobs), *_workspace_lines(world), *_other_lines(world)]


def _unit_lines(world: World, jobs: fleet_units.FleetJobs) -> list[str]:
    old, new = world.old, world.new
    system = _scheduler(world.io)[0]
    lines = [f"the units of fleet {old} could not be read ({jobs.unread}); make sure none is loaded"] if (
        jobs.unread) else []
    if system == "Linux":
        lines.extend(f"systemctl --user disable {unit} && systemctl --user enable --now "
                     f"{unit.replace(f'@{old}.', f'@{new}.')}" for unit in jobs.enabled)
        daemon = units.daemon_unit(old)
        if daemon not in jobs.enabled:
            lines.append(f"systemctl --user start {units.daemon_unit(new)}, and the timers the fleet used")
        return lines
    if system == "Darwin":
        return [*lines, *_launchd_lines(world)]
    return [*lines, f"start the fleet-monitor daemon with --fleet {new} the way this host runs it"]


def _launchd_lines(world: World) -> list[str]:
    folder = world.new_folder() / LAUNCHD_FOLDER
    jobs = sorted({plist.name.removesuffix(f".{name}.plist") for name in (world.old, world.new)
                   for source in world.policy_folders(name)
                   for plist in (source / LAUNCHD_FOLDER).glob(f"*.{name}.plist")})
    lines = [f"launchctl bootstrap gui/{os.getuid()} {folder / f'{job}.{world.new}.plist'}" for job in jobs]
    login = world.io.home / "Library" / "LaunchAgents"
    lines.extend(f"replace {plist} with {plist.name.removesuffix(f'{world.old}.plist')}{world.new}.plist, rendered "
                 f"for fleet {world.new}" for plist in sorted(login.glob(f"*.{world.old}.plist")))
    return lines or [f"render the launchd plists for fleet {world.new} as fleet-monitor-setup.md describes"]


def _workspace_lines(world: World) -> list[str]:
    policy = world.own.policy if world.own else {}
    holders = [*((f"captains.{index}", captain) for index, captain in enumerate(policy.get("captains") or [])),
               ("admiral", policy.get("admiral") or {})]
    lines = [f"rename the herdr workspace labeled {world.old} to {world.new}, if there is one"]
    for holder_key, holder in holders:
        for key in ("workspace_label", "worker_workspace_label"):
            labels = captain_spaces.listed(holder, key)
            if world.old in (label.casefold() for label in labels):
                renamed = ",".join(world.new if label.casefold() == world.old else label for label in labels)
                lines.append(f"after that, fleet_monitor_policy.py --fleet {world.new} set {holder_key}.{key} "
                             f"{renamed}")
    return lines


def _other_lines(world: World) -> list[str]:
    old, new = world.old, world.new
    return [*(f"commit {path} if a repository tracks it" for path in world.files if path.parent.name == "agents"),
            f"replace --fleet {old} and FLEET_MONITOR_FLEET={old} with {new} in shell profiles, scripts, and "
            "AGENTS.md files",
            f"tell fleets on other hosts to address NAME@{new} and to change NAME@{old} in their relays",
            f"start the agents again with fleet_agents.py agent launch NAME --fleet {new}"]
