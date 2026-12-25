"""fleet_agents.py fleet rename: give a stopped fleet a new name (spec: docs/specs/fleet-rename.md)."""

from __future__ import annotations

import contextlib

from . import fleet_rename_checks as checks
from . import fleet_rename_places as places
from . import eventlog, paths, rename_record, unit_move
from .errors import FleetError
from .lane_entry import Api
from .lockfile import single_instance
from .names import require_name


def add_parser(groups) -> None:
    """Add the fleet command group to fleet_agents.py."""
    commands = groups.add_parser("fleet", help="Rename a fleet").add_subparsers(dest="fleet_command", required=True)
    rename = commands.add_parser("rename", help="Rename a stopped fleet everywhere it is named")
    rename.add_argument("old")
    rename.add_argument("new")
    rename.add_argument("--dry-run", action="store_true", help="Print the plan and change nothing")


def run(io, args, api: Api) -> None:
    """Plan and check the rename, then carry it out unless --dry-run (R-FLEET-232, R-FLEET-233)."""
    old, new = require_name("fleet", args.old), require_name("new fleet name", args.new)
    if old == new:
        raise FleetError(f"fleet {old} already has that name")
    fleets = paths.config_root(io.env, io.home)
    alone = contextlib.nullcontext() if args.dry_run else single_instance(
        fleets / rename_record.RECORD, lambda _reason: FleetError("another fleet rename is running"))
    with alone:
        resumed = _resumed(rename_record.load(fleets), old, new)
        world = places.gather(io, old, new)
        _check_places(world, resumed)
        with checks.instances_held(world):
            jobs = checks.unit_jobs(world)
            checks.check_seats(world)
            steps = places.steps(world)
            by_hand = checks.by_hand(world, jobs)
            shown = {"fleet": old, "new_name": new, "dry_run": bool(args.dry_run)}
            if not args.dry_run:
                _carry_out(world, api, steps, shown)
    api.emit(io, {**shown, "result": "planned" if args.dry_run else "renamed",
                  "steps": [step.text for step in steps], "by_hand": by_hand})


def _resumed(pending: rename_record.Pending | None, old: str, new: str) -> bool:
    """Return whether these names finish or undo the recorded rename; refuse any other while one is recorded."""
    if pending is None:
        return False
    if {old, new} != {pending.old, pending.new}:
        raise FleetError(str(pending))
    return True


def _check_places(world: places.World, resumed: bool) -> None:
    """Refuse a missing fleet, a name in use, and a place that exists twice."""
    if not resumed:
        if not places.exists(world):
            known = ", ".join(fleet.name for fleet in world.fleets) or "(none)"
            raise FleetError(f"no fleet named {world.old!r}; known: {known}")
        taken = [step.place for step in places.steps(world.reversed())]
        if taken:
            raise FleetError(f"fleet name {world.new!r} is already used: {'; '.join(taken)}")
    names = (world.old, world.new)
    for twice in ([folder for name in names for folder in world.policy_folders(name)],
                  [world.state(name) for name in names if world.state(name).exists()]):
        if len(twice) > 1:
            raise FleetError(f"{' and '.join(map(str, twice))} both exist; move the unused one aside by hand, since "
                             "the rename never merges two folders")
    for name in names:
        record = unit_move.state_path(paths.config_root(world.io.env, world.io.home) / name)
        if record.exists():
            raise FleetError(f"{record} records an unfinished folder move; start the fleet's daemon once to finish it")


def _carry_out(world: places.World, api: Api, steps: list[places.Step], shown: dict) -> None:
    """Run each step under the record that makes a stop recoverable (R-FLEET-234, R-FLEET-235)."""
    io, old, new = world.io, world.old, world.new
    fleets = paths.config_root(io.env, io.home)
    attempt = rename_record.Pending(old, new)
    resumed = rename_record.load(fleets) is not None
    if not resumed:
        rename_record.write(fleets, old, new, eventlog.stamp(io.now()))
    done: list[str] = []
    try:
        for step in steps:
            step.run()
            done.append(step.text)
            api.append(io, new, f"fleet rename {old} to {new}: {step.text}")
        api.append(io, new, f"fleet rename {old} to {new} complete")
        rename_record.clear(fleets)
    except BaseException as error:
        reason = str(error) or type(error).__name__
        if not done and not resumed:
            rename_record.clear(fleets)
            raise FleetError(f"nothing was changed: {reason}") from error
        api.emit(io, {**shown, "result": "partial", "done": done,
                      "remaining": [step.text for step in steps[len(done):]],
                      "finish": attempt.finish, "undo": attempt.undo})
        raise FleetError(f"the rename stopped: {reason}; {attempt}") from error
