"""Backend Capacity: Allocation at Seat Start, the locked host-wide backend seat record."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from . import backend_allocation, backends, fleet_scope, paths, yamlio
from .errors import FleetError
from .lockfile import locked
from .policy import PolicyStore
from .watchlist import load_watch


def record_path(env: Mapping[str, str], home: Path) -> Path:
    """Return the one host-wide record in the quartermaster's XDG state folder."""
    return paths.state_home(env, home) / "quartermaster" / "backend-seats.yaml"


def read(path: Path, live, *, write: bool = False) -> list[dict]:
    """Read and prune against live herdr names; the caller holds the lock when writing."""
    if not path.exists():
        return []
    data = yamlio.plain_mapping(yamlio.load_mapping(path))
    rows = data.get("seats")
    required = ("fleet", "agent", "backend", "started_at")
    if not isinstance(rows, list):
        raise FleetError(f"invalid backend seat record {path}")
    if any(not isinstance(row, dict) or
           any(not isinstance(row.get(key), str) or not row[key] for key in required) for row in rows):
        raise FleetError(f"invalid backend seat record {path}")
    keys = [(row["fleet"], row["agent"].casefold()) for row in rows]
    if len(keys) != len(set(keys)):
        raise FleetError(f"duplicate backend seats in {path}")
    if live is None:
        return rows
    names = {seat.name.casefold() for seat in live}
    pruned = [row for row in rows if row["agent"].casefold() in names]
    if write and pruned != rows:
        yamlio.write_checked(path, {"seats": pruned})
    return pruned


def reading(env: Mapping[str, str], home: Path, live) -> list[dict]:
    """Read under the record lock, pruning in memory for read-only capacity consumers."""
    path = record_path(env, home)
    if not path.exists():
        return []
    with locked(path):
        return read(path, live)


def fleet_view(env, store: PolicyStore, policy: dict, live, *, registry: list[dict], records: list[dict], fleet: str):
    """Return a fleet's live seats and assignments under the shared attribution rule."""
    watch = load_watch(store.hang_watch_path(policy))
    reserved = fleet_scope.reserved_names(policy)
    scoped = [(captain, fleet_scope.captain_scope(live, captain, watch, reserved)) for captain in policy["captains"]]
    found = fleet_scope.assignments(lambda root: backends.work_area_entries(env, root), scoped, reserved,
                                    registry=registry, records=records, fleet=fleet)
    if found.errors:
        raise FleetError("; ".join(found.errors))
    return live_view(live, scoped, records, fleet), found.backends


def live_view(live, scoped, records: list[dict], fleet: str):
    """Include every recorded live agent, even when its pane moved outside the worker workspace."""
    result = fleet_scope.unique_seats(scoped)
    recorded = {row["agent"].casefold() for row in records if row["fleet"] == fleet}
    present = {seat.name.casefold() for seat in result}
    result.extend(backends.SeatView(seat.name, seat.kind, seat.state) for seat in live
                  if seat.name.casefold() in recorded - present)
    return result


def counts(env, home: Path, live, registry: list[dict], records: list[dict]) -> dict[str, dict[str | None, int]]:
    """Count every configured fleet through the same scope and live-count functions as usage and wakes."""
    result = {}
    for fleet, directory in paths.configured_fleets(env, home):
        store = PolicyStore(directory)
        seats, assigned = fleet_view(env, store, store.load_valid(), live,
                                     registry=registry, records=records, fleet=fleet)
        result[fleet] = backend_allocation.count_live(seats, assigned)
    return result
