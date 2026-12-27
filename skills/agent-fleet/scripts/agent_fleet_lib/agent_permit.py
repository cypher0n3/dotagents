"""Who may run an agent action: a captain, the quartermaster, or the operator."""

from __future__ import annotations

from . import admiral_role, quartermaster_role
from .agent_target import Target
from .errors import FleetError
from .herdr import caller_pane, seat_on
from .paths import config_dir
from .policy import PolicyStore

# The actions that are also the name of an agent subcommand taking only the agent's name.
_COMMANDS = frozenset({"launch", "relaunch", "stop"})


def caller(io, target: Target, found: list, fleet: str, *, action: str) -> str:
    """Return an authorized caller; captains cannot run other captains."""
    return authorized(io, found, fleet, target.name, action=action,
                      captains_allowed=lambda captains: who_else(target, captains))


def authorized(io, found: list, fleet: str, name: str, *, action: str, captains_allowed) -> str:
    """Return the caller allowed to act on name: the operator, the quartermaster, the admiral, or the captains
    captains_allowed picks from the fleet's captains; an agent never acts on itself."""
    pane = caller_pane(io.env)
    if not pane:
        return "operator"
    who = seat_on(found, pane)
    if who is None:
        raise FleetError(f"caller pane {pane} is not a live agent")
    if not who.name:
        raise FleetError(f"caller pane {pane} has no herdr agent name, so it cannot be identified; "
                         f"name it with: herdr agent rename {pane} <your agent name>")
    loaded = policy(io, fleet)
    quartermaster = quartermaster_role.resolve_role_holder(loaded, io.env, io.home) if loaded else None
    permitted = captains_allowed([captain["name"] for captain in (loaded or {}).get("captains", [])])
    allowed = {item.casefold() for item in permitted}
    if quartermaster:
        allowed.add(quartermaster.casefold())
    admiral = admiral_role.name(loaded or {})
    if who.name.casefold() == name.casefold():
        raise FleetError(self_refusal([*permitted, quartermaster, admiral], action, name))
    if admiral:
        allowed.add(admiral.casefold())
    if who.name.casefold() in allowed:
        return who.name
    raise FleetError(refusal(permitted, quartermaster, action, name))


def policy(io, fleet: str) -> dict | None:
    """Return the validated fleet policy, or None when it is missing; an invalid one raises FleetError."""
    store = PolicyStore(config_dir(io.env, io.home, fleet))
    return store.load_valid() if store.exists() else None


def who_else(target: Target, captains: list[str]) -> list[str]:
    """Return who may act besides the quartermaster and the operator.

    An entry with no captain belongs to the fleet's one captain. A captain, and an entry with no captain in a
    multi-captain fleet, stays with the quartermaster or the operator.
    """
    folded = {captain.casefold() for captain in captains}
    if target.name.casefold() in folded:
        return []
    if not target.entry.get("captain"):
        return list(captains) if len(captains) == 1 else []
    return [str(target.entry["captain"])]


def self_refusal(allowed: list[str | None], action: str, name: str) -> str:
    """Return why an agent may not act on itself, who may instead, and the command they run."""
    others = {who.casefold(): who for who in allowed if who and who.casefold() != name.casefold()}
    text = f"an agent may not act on itself; ask {' or '.join([*others.values(), 'the operator'])}"
    if action in _COMMANDS:
        return f"{text} to run: fleet_agents.py agent {action} {name}"
    return f"{text} to {action} {name}"


def refusal(permitted: list[str], quartermaster: str | None, action: str, name: str) -> str:
    """Return why this caller may not act."""
    who = f"the quartermaster ({quartermaster})" if quartermaster else "the quartermaster"
    if permitted:
        return f"only {permitted[0]}, {who}, or the operator may {action} {name}"
    return f"only {who} or the operator may {action} {name}"
