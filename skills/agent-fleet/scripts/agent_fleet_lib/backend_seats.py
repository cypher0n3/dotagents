"""Backend Capacity: Allocation at Seat Start, the locked host-wide backend seat record."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from . import backend_allocation, backends, fleet_scope, paths, seat_owner, seat_records, temp_agents
from .errors import FleetError
from .lockfile import locked
from .policy import PolicyStore
from .watchlist import load_watch

UNPLACED = "seats with no entry were not placed"


def record_path(env: Mapping[str, str], home: Path) -> Path:
    """Return the one host-wide record in the quartermaster's XDG state folder."""
    return paths.state_home(env, home) / "quartermaster" / "backend-seats.yaml"


def read(path: Path, live, *, write: bool = False) -> list[dict]:
    """Read and prune against live herdr names; the caller holds the lock when writing."""
    return seat_records.live_rows(path, live, ("fleet", "agent", "backend", "started_at"), "backend seat",
                                  write=write, key=lambda row: (row["fleet"], row["agent"].casefold()))


def reading(env: Mapping[str, str], home: Path, live) -> list[dict]:
    """Read under the record lock, pruning in memory for read-only capacity consumers."""
    path = record_path(env, home)
    if not path.exists():
        return []
    with locked(path):
        return read(path, live)


def _scoped(store: PolicyStore, policy: dict, live) -> tuple[frozenset[str], list[tuple[dict, list]]]:
    """Return the fleet's reserved names and each captain paired with its captain scope."""
    watch = load_watch(store.hang_watch_path(policy))
    reserved = fleet_scope.reserved_names(policy)
    return reserved, [(captain, fleet_scope.captain_scope(live, captain, watch, reserved))
                      for captain in policy["captains"]]


def fleet_view(env, store: PolicyStore, policy: dict, live, *, registry: list[dict], records: list[dict], fleet: str,
               placed=()):
    """Return a fleet's live seats and assignments under the shared attribution rule."""
    reserved, scoped = _scoped(store, policy, live)
    found = fleet_scope.assignments(lambda root: backends.work_area_entries(env, root), scoped, reserved,
                                    registry=registry, records=records, fleet=fleet, placed=placed)
    if found.errors:
        raise FleetError("; ".join(found.errors))
    return live_view(live, scoped, records, fleet, placed), found.backends


def live_view(live, scoped, records: list[dict], fleet: str, placed=()):
    """Include every recorded live agent, even when its pane moved outside the worker workspace, and placed seats."""
    result = fleet_scope.unique_seats([*scoped, ({}, list(placed))])
    recorded = {row["agent"].casefold() for row in records if row["fleet"] == fleet}
    present = {seat.name.casefold() for seat in result}
    result.extend(backends.SeatView(seat.name, seat.kind, seat.state) for seat in live
                  if seat.name.casefold() in recorded - present)
    return result


def placement(env: Mapping[str, str], home: Path, live, records: list[dict], *, prune: bool = True,
              entries_of: Callable[[str], tuple[dict, str | None]] | None = None) -> seat_owner.Placement:
    """Place the live seats no configured fleet names or scopes (Backend Capacity, Seats With No Entry).

    Raises FleetError naming what could not be read, since a missing fleet would misplace seats.
    """
    facts = []
    problems = []
    for fleet, directory in paths.configured_fleets(env, home):
        store = PolicyStore(directory)
        try:
            policy = store.load_valid()
            reserved, scoped = _scoped(store, policy, live)
        except FleetError as error:
            problems.append(f"fleet {fleet}: {error}")
            continue
        names = {name.casefold() for name in reserved}
        names.update(row["agent"].casefold() for row in records if row["fleet"] == fleet)
        for captain in policy["captains"]:
            entries, error = (entries_of or (lambda root: backends.work_area_entries(env, root)))(
                str(captain["work_area"]))
            if error:
                problems.append(f"fleet {fleet}: {error}")
            names.update(name.casefold() for name in entries)
        panes = frozenset(seat.pane for _captain, seats in scoped for seat in seats)
        facts.append(seat_owner.FleetFacts(fleet, frozenset(names), panes))
    try:
        temp = {row["agent"].casefold(): row["fleet"] for row in temp_agents.reading(env, home, live, prune=prune)}
    except FleetError as error:
        problems.append(str(error))
    if problems:
        raise FleetError(f"{UNPLACED}: {'; '.join(problems)}")
    return seat_owner.place(facts, live, temp)


def counts(env, home: Path, live, registry: list[dict], records: list[dict], *,
           warn: Callable[[str], None] | None = None) -> dict[str, dict[str | None, int]]:
    """Count every configured fleet through the same scope and live-count functions as usage and wakes.

    With warn, an unreadable placement is reported through it and no seat is placed; without, it raises.
    """
    result = {}
    try:
        found = placement(env, home, live, records)
    except FleetError as error:
        if warn is None:
            raise
        warn(str(error))
        found = seat_owner.Placement()
    for fleet, directory in paths.configured_fleets(env, home):
        store = PolicyStore(directory)
        seats, assigned = fleet_view(env, store, store.load_valid(), found.visible(live, fleet),
                                     registry=registry, records=records, fleet=fleet,
                                     placed=found.placed.get(fleet, ()))
        result[fleet] = backend_allocation.count_live(seats, assigned)
    return result
