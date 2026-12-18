"""One live backend reading shared by wake content and full-fleet decisions (Backend Capacity)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import backends, captain_tick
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


def fleet_seats(ctx: Context) -> list[backends.SeatView]:
    """Return every captain's agents once each, excluding captain seats."""
    seen: dict[str, Seat] = {}
    for captain in ctx.policy["captains"]:
        seen.update((seat.pane, seat) for seat in captain_tick.scope(ctx, captain))
    return [backends.SeatView(name=seat.name, kind=seat.kind, state=seat.state) for seat in seen.values()]


def _entry_assignments(ctx: Context) -> tuple[dict[str, str], list[str], bool]:
    """Read worker entries, retaining offline assignments and any unassigned worker as uncertainty."""
    assigned: dict[str, str] = {}
    errors: list[str] = []
    scoped: list[tuple[dict, dict[str, str]]] = []
    captains = {name.casefold() for name in ctx.reserved}
    unassigned = False
    for captain in ctx.policy["captains"]:
        entries, error = backends.work_area_entries(ctx.env, str(captain["work_area"]))
        mapping = {}
        if error:
            errors.append(error)
        for name, entry in entries.items():
            if name.casefold() in captains:
                continue
            backend = backends.entry_backend(entry)
            if backend is None:
                unassigned = True
            else:
                mapping[name.casefold()] = backend
                assigned.setdefault(name.casefold(), backend)
        scoped.append((captain, mapping))
    for captain, mapping in scoped:
        for seat in captain_tick.scope(ctx, captain):
            backend = mapping.get(seat.name.casefold())
            if backend:
                assigned[seat.name.casefold()] = backend
            else:
                unassigned = True
    return assigned, errors, unassigned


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
    assignments, errors, unassigned = _entry_assignments(ctx)
    warnings.extend(error for error in errors if error not in warnings)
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
    _degraded(ctx.degraded.leave, "", warnings)
    reading = backends.Reading(ctx.policy, ctx.fleet, registry, fleet_seats(ctx), assignments,
                               assignments_known=not errors)
    return Capacity(reading, not errors and not unassigned and is_full(reading))


def hold(capacity: Capacity, found: Found, record: dict, warnings: list[str]) -> None:
    """Hold both low-work reasons while full, retaining their first eligible release without cooldown."""
    held = LOW_WORK.intersection([found.low_work])
    if not held.intersection(record.get("capacity_held") or []):
        record.pop("capacity_held", None)
    if not capacity.full or not held:
        return
    record["capacity_held"] = sorted(held)
    warnings.extend(f"{reason}: fleet full" for reason in sorted(held))
    found.reasons[:] = [reason for reason in found.reasons if reason not in held]


def section(ctx: Context, found: Found, warnings: list[str], running: int) -> list[str]:
    """Render the cached reading for dispatch-encouraging reasons, retaining the minimum without backends."""
    if not {"work-pending", "backlog-review", "hourly-duties"}.intersection(found.reasons):
        return []
    minimum = ctx.policy["gates"]["min_other_agents_working"]
    lines = [f"Working agents: {running}, minimum {minimum} while ready work remains"]
    capacity = ctx.capacity if ctx.capacity is not None else read(ctx, warnings)
    if capacity.reading is None:
        return lines
    return lines + backends.section(capacity.reading, ctx.fetch, warnings.append)


def _degraded(change: Callable[..., None], detail: str, warnings: list[str]) -> None:
    """Record degraded state; a failed event write is visible in the wake."""
    args = (backends.COMPONENT, backends.UNREADABLE, detail) if detail else (backends.COMPONENT, backends.UNREADABLE)
    if failure := record_change(change, *args):
        warnings.append(failure)
