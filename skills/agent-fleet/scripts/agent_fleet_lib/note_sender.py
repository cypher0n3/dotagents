"""Who may send an agent note: the fleet's captain, its quartermaster, or a coder whose captain is missing or hung.

Spec: Desktop Notifications, Agent Notes, Who May Send (R-FLEET-164).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fleet_config import unique_named

from .errors import FleetError
from .herdr import Seat
from . import admiral_role, captain_spaces
from .notes import CAPTAIN_LABEL

REFUSED = "only the fleet's captain or quartermaster may send a note"


@dataclass(frozen=True)
class Sender:
    """The sender identity, owning captain, and optional coder fallback line."""

    name: str
    role: str
    captain: dict
    captain_line: str = ""


def identify(pane: str, seats: list[Seat], policy: dict, quartermaster: str | None,
             open_keys: Callable[[dict], set[str]], *, rows: captain_spaces.Rows | None = None) -> Sender:
    """Return the sender seated in pane, or raise FleetError naming why it may not send.

    open_keys returns the keys of the open cards in a captain's fleet log; rows reads herdr's workspace list, so a
    coder in a label-only worker workspace finds its captain.
    """
    if not pane:
        raise FleetError(f"{REFUSED}; the caller has no herdr pane (HERDR_PANE_ID is unset)")
    seat = next((seat for seat in seats if seat.pane == pane), None)
    if seat is None:
        raise FleetError(f"{REFUSED}; pane {pane} is not a live agent")
    captains = policy["captains"]
    if not captains:
        raise FleetError(f"{REFUSED}; the fleet's policy has no captain whose fleet log can record it")
    folded = seat.name.casefold()
    captain = unique_named(captains, seat.name, lambda item: item["name"], FleetError)
    if captain is not None:
        return Sender(captain["name"], "captain", captain)
    admiral = admiral_role.name(policy)
    if admiral and admiral.casefold() == folded:
        return Sender(admiral, "admiral", captains[0])
    if quartermaster and quartermaster.casefold() == folded:
        return Sender(quartermaster, "quartermaster", captains[0])
    return _coder(seat, captains, open_keys, rows)


def _coder(seat: Seat, captains: list[dict], open_keys: Callable[[dict], set[str]],
           rows: captain_spaces.Rows | None) -> Sender:
    """Return a coder sender while the daemon reports its captain missing or hung."""
    notes = captain_spaces.Notes()
    workers = captain_spaces.watched(captains, rows, notes)
    own = next((captain for captain in captains if seat.workspace in workers[captain["name"]]),
               captains[0] if len(captains) == 1 else None)
    if own is None:
        detail = f"; a worker workspace may be missing: {'; '.join(notes)}" if notes else ""
        raise FleetError(f"{REFUSED}; {seat.name} works for no captain of this fleet{detail}")
    state = captain_state(own["name"], open_keys(own))
    if not state:
        raise FleetError(f"{REFUSED}; a coder may send one only while the daemon reports its captain {own['name']} "
                         "missing or hung")
    return Sender(seat.name, "coder", own, f"{CAPTAIN_LABEL}{own['name']} is {state}")


def captain_state(captain: str, keys: set[str]) -> str:
    """Return missing or hung from the captain's open daemon cards, or '' when neither is open."""
    captain = captain.casefold()
    keys = {key.casefold() for key in keys}
    missing = f"captain-missing:{captain}"
    if any(key == missing or key.startswith(f"{missing}:") for key in keys):
        return "missing"
    return "hung" if f"no-idle:{captain}" in keys else ""
