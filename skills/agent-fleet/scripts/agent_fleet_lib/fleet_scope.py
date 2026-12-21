"""Which live seats are a fleet's agents and which backend each uses: one rule for the daemon and `usage`.

Spec: Backend Capacity, Capacity View and Visibility Without Enforcement and Counting Use.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, field

from . import backend_allocation, backends
from .herdr import Seat
from .watchlist import entries_for, entry_key

ROLES = ("quartermaster", "admiral")


def reserved_names(policy: dict) -> frozenset[str]:
    """Return every captain, quartermaster, and admiral name the policy holds; none of them is a worker."""
    names = {captain["name"] for captain in policy["captains"]}
    names.update(policy[role]["name"] for role in ROLES if role in policy)
    return frozenset(names)


def pane_entry(seat: Seat) -> str:
    """Return the hang watch entry that names a seat by its pane ID: pane:<pane id>."""
    return f"pane:{seat.pane}"


def captain_scope(seats: list[Seat], captain: dict, watch: dict[str, list[str]], reserved: Collection[str],
                  captain_panes: Collection[str] = ()) -> list[Seat]:
    """Return the captain's agents: seats in its worker workspace plus its watched names and panes.

    A reserved name or a pane known to hold a captain is never an agent.
    """
    watched = {entry_key(name) for name in entries_for(watch, captain["name"])}
    folded = {name.casefold() for name in reserved}
    return [seat for seat in seats if seat.name.casefold() not in folded and seat.pane not in captain_panes
            and (seat.workspace == captain["worker_workspace_id"] or entry_key(seat.name) in watched
                 or pane_entry(seat) in watched)]


@dataclass(frozen=True)
class Assignments:
    """Name-to-backend for a fleet's agents, unreadable entry files, and whether any agent has no backend."""

    backends: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    unassigned: bool = False


def assignments(entries_of: Callable[[str], tuple[dict, str | None]], scoped: list[tuple[dict, list[Seat]]],
                reserved: Collection[str], *, registry: list[dict] | None = None,
                records: list[dict] | None = None, fleet: str = "") -> Assignments:
    """Read each captain's worker entries and match its scoped seats against them.

    entries_of reads a work area's agents map, or ({}, error), as backends.work_area_entries does.
    scoped pairs each captain with its captain_scope. A seat takes its own captain's entry first.
    """
    assigned: dict[str, str] = {}
    errors: list[str] = []
    folded_reserved = {name.casefold() for name in reserved}
    unassigned = False
    per_captain: list[tuple[dict[str, str], list[Seat]]] = []
    for captain, seats in scoped:
        entries, error = entries_of(str(captain["work_area"]))
        if error:
            errors.append(error)
        resolved = backend_allocation.assignments(entries, registry or [], records or [], fleet)
        mapping: dict[str, str] = {}
        for name in entries:
            if name.casefold() in folded_reserved:
                continue
            backend = resolved.get(name.casefold())
            if backend is None:
                unassigned = True
            else:
                mapping[name.casefold()] = backend
                assigned.setdefault(name.casefold(), backend)
        assigned.update({row["agent"].casefold(): row["backend"] for row in records or [] if row["fleet"] == fleet})
        mapping.update({key: value for key, value in assigned.items() if key not in mapping})
        per_captain.append((mapping, seats))
    for mapping, seats in per_captain:
        for seat in seats:
            backend = mapping.get(seat.name.casefold())
            if backend:
                assigned[seat.name.casefold()] = backend
            else:
                unassigned = True
    return Assignments(assigned, errors, unassigned)


def unique_seats(scoped: list[tuple[dict, list[Seat]]]) -> list[backends.SeatView]:
    """Return every scoped seat once, by pane, as the view backend counting reads."""
    seen: dict[str, Seat] = {}
    for _captain, seats in scoped:
        seen.update((seat.pane, seat) for seat in seats)
    return [backends.SeatView(name=seat.name, kind=seat.kind, state=seat.state) for seat in seen.values()]
