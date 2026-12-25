"""Which fleet holds a live seat that no fleet names: one rule for wakes, `usage`, and the start check.

Spec: Backend Capacity, Seats With No Entry (R-FLEET-220).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .herdr import Seat


@dataclass(frozen=True)
class FleetFacts:
    """One fleet's lowercase names (reserved, entries, recorded agents) and the panes its captains' scopes hold."""

    name: str
    names: frozenset[str]
    panes: frozenset[str]

    def holds(self, seat: Seat) -> bool:
        """Return whether this fleet names the seat or holds it in scope."""
        return seat.name.casefold() in self.names or seat.pane in self.panes


@dataclass(frozen=True)
class Placement:
    """Seats with no entry: placed per fleet or unattributed, in herdr order, and panes a record claims."""

    placed: dict[str, list[Seat]] = field(default_factory=dict)
    unattributed: list[Seat] = field(default_factory=list)
    claimed: dict[str, str] = field(default_factory=dict)

    def visible(self, live: list[Seat], fleet: str) -> list[Seat]:
        """Return the live seats this fleet may scope: every seat but those a record gives another fleet."""
        return [seat for seat in live if self.claimed.get(seat.pane, fleet) == fleet]


def place(fleets: list[FleetFacts], live: list[Seat], temp: Mapping[str, str] | None = None) -> Placement:
    """Place each seat no fleet names: its temporary-agent record's fleet, else stay in a scope holding it,
    else the only fleet, else its workspace neighbours' one fleet, else none.

    temp maps a lowercase agent name to the fleet its record names.
    """
    result = Placement()
    known = {fleet.name for fleet in fleets}
    for seat in live:
        if any(seat.name.casefold() in fleet.names for fleet in fleets):
            continue
        recorded = (temp or {}).get(seat.name.casefold())
        if recorded in known:
            result.claimed[seat.pane] = recorded
            result.placed.setdefault(recorded, []).append(seat)
            continue
        if any(fleet.holds(seat) for fleet in fleets):
            continue
        owner = fleets[0].name if len(fleets) == 1 else _neighbour_fleet(fleets, live, seat)
        if owner is None:
            result.unattributed.append(seat)
        else:
            result.placed.setdefault(owner, []).append(seat)
    return result


def _neighbour_fleet(fleets: list[FleetFacts], live: list[Seat], seat: Seat) -> str | None:
    """Return the one fleet that holds the other seats in this seat's workspace, or None."""
    found = {fleet.name for other in live if other.workspace == seat.workspace and other.pane != seat.pane
             for fleet in fleets if fleet.holds(other)}
    return found.pop() if len(found) == 1 else None
