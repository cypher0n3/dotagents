"""`agent temp NAME`: record a live seat with no entry as the fleet's temporary agent (R-FLEET-221).

Spec: docs/specs/fleet-config.md, Agent Tool; Backend Capacity, Seats With No Entry.
"""

from __future__ import annotations

from . import agent_permit, backend_start, quartermaster_role, temp_agents
from .errors import FleetError
from .herdr import unique_named_seat

EXAMPLE = """Example:
  agent:
    temp:
      fleet: "alpha"
      name: "codex-u12"
"""


def run(io, args, fleet: str, api) -> int:
    """Refuse a seat that is not live or has an entry, check the caller, then write and print the row."""
    live = backend_start.listing(io.herdr_run)
    seat = unique_named_seat(live, args.name)
    if seat is None:
        raise FleetError(f"{args.name} is not a live seat")
    who = agent_permit.authorized(io, live, fleet, seat.name, action="record a temporary agent named",
                                  captains_allowed=list)
    _config, _path, document = api.loaded(io)
    if any(str(key).casefold() == seat.name.casefold() for key in api.entries(document)):
        raise FleetError(f"{seat.name} has an entry in fleet {fleet}; it is not a temporary agent")
    row = temp_agents.record(io.env, io.home, fleet, seat.name, pane=seat.pane, live=live, now=io.now(),
                             allow_move=_may_move(io, fleet, who))
    api.emit(io, {"action": "temp", **row})
    return 0


def _may_move(io, fleet: str, who: str) -> bool:
    """Return whether the caller may move a seat recorded for another fleet: the operator or the quartermaster."""
    if who == "operator":
        return True
    loaded = agent_permit.policy(io, fleet)
    quartermaster = quartermaster_role.resolve_role_holder(loaded, io.env, io.home) if loaded else None
    return bool(quartermaster) and who.casefold() == quartermaster.casefold()
