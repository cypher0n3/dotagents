"""One live backend reading shared by wake content and full-fleet decisions (Backend Capacity)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import backend_seats, backends, captain_find, captain_spaces, captain_tick, fleet_scope, paths, seat_owner
from .degraded import record_change
from .errors import FleetError
from .herdr import Seat
from .reasons import Found

if TYPE_CHECKING:
    from .captain_tick import Context

LOW_WORK = frozenset({"work-pending", "backlog-review"})


@dataclass(frozen=True)
class Capacity:
    """A tick's registry and live agent reading, with fullness proved only from readable inputs."""

    reading: backends.Reading | None
    full: bool = False


def _scoped(ctx: Context) -> list[tuple[dict, list[Seat]]]:
    """Pair each captain with its agents, running the captain lookup once for the whole fleet."""
    panes = captain_tick.captain_panes(ctx)
    return [(captain, fleet_scope.captain_scope(ctx.seats, captain, ctx.watch, ctx.reserved, panes,
                                                workers=set(captain_find.worker_workspaces(ctx, captain)[0])))
            for captain in ctx.policy["captains"]]


def _entries(ctx: Context, work_area: str) -> tuple[dict, str | None]:
    """Return the work area's agents map from the configuration the tick loaded, else read it now."""
    loaded = ctx.configs.get(work_area)
    if loaded is None:
        return backends.work_area_entries(ctx.env, work_area)
    config, error = loaded
    return ({}, error) if error else backends.config_entries(config, work_area)


def is_full(reading: backends.Reading) -> bool:
    """Prove every backend used or limited for the fleet is unavailable or has no spare thread."""
    settings = reading.policy.get("backends") or {}
    holders = list(settings.get("holders") or [reading.fleet])
    names = set(reading.assignments.values())
    names.update(item["name"] for item in reading.backends if backends.lane_limit(item, holders) is not None)
    registry = {item["name"]: item for item in reading.backends}
    if (not names or not names.issubset(registry) or not reading.assignments_known
            or backends.working_count(reading.seats) is None):
        return False
    for name in names:
        backend = registry[name]
        if backend["status"] != "available":
            continue
        limit = backends.lane_limit(backend, holders)
        seats = [seat for seat in reading.seats if reading.assignments.get(seat.name.casefold()) == name]
        working = backends.working_count(seats)
        if limit is None or working is None or working < limit:
            return False
    return True


def read(ctx: Context, warnings: list[str]) -> Capacity:
    """Read once per tick; unknown capacity permits a wake and leaves a visible warning."""
    scoped = _scoped(ctx)
    found = fleet_scope.assignments(lambda work_area: _entries(ctx, work_area), scoped, ctx.reserved)
    warnings.extend(error for error in found.errors if error not in warnings)
    warnings.extend(note for captain in ctx.policy["captains"]
                    for note in captain_find.worker_workspaces(ctx, captain)[1] if note not in warnings)
    try:
        if ctx.registry_path is None:
            raise FleetError("no backend registry path")
        registry = backends.load_registry(ctx.registry_path)
    except FleetError as error:
        _degraded(ctx.degraded.enter, str(error), warnings)
        warning = f"degraded: {backends.COMPONENT}: {backends.UNREADABLE}"
        if warning not in warnings:
            warnings.append(warning)
        return Capacity(None)
    try:
        records = backend_seats.reading(ctx.env, paths.user_home(ctx.env), ctx.seats)
    except FleetError as error:
        warnings.append(str(error))
        return Capacity(None)
    placement = _placement(ctx, records, warnings)
    placed = placement.placed.get(ctx.fleet, [])
    scoped = [(captain, placement.visible(seats, ctx.fleet)) for captain, seats in scoped]
    found = fleet_scope.assignments(lambda work_area: _entries(ctx, work_area), scoped, ctx.reserved,
                                    registry=registry, records=records, fleet=ctx.fleet, placed=placed)
    _degraded(ctx.degraded.leave, "", warnings)
    seats = backend_seats.live_view(ctx.seats, scoped, records, ctx.fleet, placed)
    reading = backends.Reading(ctx.policy, ctx.fleet, registry, seats, found.backends,
                               assignments_known=not found.errors,
                               unattributed=[backends.SeatView(seat.name, seat.kind, seat.state)
                                             for seat in placement.unattributed])
    return Capacity(reading, not found.errors and not found.unassigned and is_full(reading))


def _placement(ctx: Context, records: list[dict], warnings: list[str]) -> seat_owner.Placement:
    """Place seats with no entry; when a fleet cannot be read, place none and say why."""
    notes = captain_spaces.Notes()
    try:
        found = backend_seats.placement(ctx.env, paths.user_home(ctx.env), ctx.seats, records,
                                        entries_of=lambda work_area: _entries(ctx, work_area),
                                        rows=captain_find.workspace_reader(ctx), notes=notes)
        warnings.extend(note for note in dict.fromkeys(notes) if note not in warnings)
        return found
    except FleetError as error:
        if str(error) not in warnings:
            warnings.append(str(error))
        return seat_owner.Placement()


def working_cap(policy: dict, running: int) -> str:
    """Return the cap detail when gates.max_agents_working is set and that many agents already work, else empty."""
    limit = policy["gates"].get("max_agents_working")
    return f" ({running} working, limit {limit})" if limit is not None and running >= limit else ""


def hold(capacity: Capacity, found: Found, record: dict, warnings: list[str], cap: str = "") -> None:
    """Hold both low-work reasons while full or at the working cap, keeping their release free of cooldown."""
    held = LOW_WORK.intersection([found.low_work])
    if not held.intersection(record.get("capacity_held") or []):
        record.pop("capacity_held", None)
    if not (capacity.full or cap) or not held:
        return
    record["capacity_held"] = sorted(held)
    warnings.extend(f"{reason}: fleet full{cap}" for reason in sorted(held))
    found.reasons[:] = [reason for reason in found.reasons if reason not in held]


def section(ctx: Context, found: Found, warnings: list[str], running: int) -> list[str]:
    """Render the cached reading for dispatch-encouraging reasons, retaining the minimum without backends."""
    if not {"work-pending", "backlog-review", "hourly-duties"}.intersection(found.reasons):
        return []
    minimum = ctx.policy["gates"]["min_other_agents_working"]
    cap = ctx.policy["gates"].get("max_agents_working")
    limit = "" if cap is None else f", limit {cap}"
    lines = [f"Working agents: {running}, minimum {minimum} while ready work remains{limit}"]
    capacity = ctx.capacity if ctx.capacity is not None else read(ctx, warnings)
    if capacity.reading is None:
        return lines
    return lines + backends.section(capacity.reading, ctx.fetch, warnings.append)


def _degraded(change: Callable[..., None], detail: str, warnings: list[str]) -> None:
    """Record degraded state; a failed event write is visible in the wake."""
    args = (backends.COMPONENT, backends.UNREADABLE, detail) if detail else (backends.COMPONENT, backends.UNREADABLE)
    if failure := record_change(change, *args):
        warnings.append(failure)
