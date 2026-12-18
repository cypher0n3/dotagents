"""Who may send an agent note: the fleet's lead, its coordinator, or a coder whose lead is missing or hung.

Spec: Desktop Notifications, Agent Notes, Who May Send (R-FLEET-164).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .errors import FleetError
from .herdr import Seat
from .notes import LEAD_LABEL

REFUSED = "only the fleet's lead or coordinator may send a note"


@dataclass(frozen=True)
class Sender:
    """The note's sender: its seat name, its role, the lead whose fleet log holds its card, and a coder's lead line."""

    name: str
    role: str
    lead: dict
    lead_line: str = ""


def identify(pane: str, seats: list[Seat], policy: dict, coordinator: str | None,
             open_keys: Callable[[dict], set[str]]) -> Sender:
    """Return the sender seated in pane, or raise FleetError naming why it may not send.

    open_keys returns the keys of the open cards in a lead's fleet log.
    """
    if not pane:
        raise FleetError(f"{REFUSED}; the caller has no herdr pane (HERDR_PANE_ID is unset)")
    seat = next((seat for seat in seats if seat.pane == pane), None)
    if seat is None:
        raise FleetError(f"{REFUSED}; pane {pane} is not a live agent")
    leads = policy["leads"]
    folded = seat.name.casefold()
    lead = next((lead for lead in leads if lead["name"].casefold() == folded), None)
    if lead is not None:
        return Sender(lead["name"], "lead", lead)
    if coordinator and coordinator.casefold() == folded:
        return Sender(coordinator, "coordinator", leads[0])
    return _coder(seat, leads, open_keys)


def _coder(seat: Seat, leads: list[dict], open_keys: Callable[[dict], set[str]]) -> Sender:
    """Return a coder sender while the daemon reports its lead missing or hung."""
    own = next((lead for lead in leads if lead.get("worker_workspace_id") == seat.workspace),
               leads[0] if len(leads) == 1 else None)
    if own is None:
        raise FleetError(f"{REFUSED}; {seat.name} works for no lead of this fleet")
    state = lead_state(own["name"], open_keys(own))
    if not state:
        raise FleetError(f"{REFUSED}; a coder may send one only while the daemon reports its lead {own['name']} "
                         "missing or hung")
    return Sender(seat.name, "coder", own, f"{LEAD_LABEL}{own['name']} is {state}")


def lead_state(lead: str, keys: set[str]) -> str:
    """Return missing or hung from the lead's open daemon cards, or '' when neither is open."""
    lead = lead.casefold()
    keys = {key.casefold() for key in keys}
    missing = f"lead-missing:{lead}"
    if any(key == missing or key.startswith(f"{missing}:") for key in keys):
        return "missing"
    return "hung" if f"no-idle:{lead}" in keys else ""
