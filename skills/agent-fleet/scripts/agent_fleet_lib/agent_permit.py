"""Who may run an agent action: a captain, the quartermaster, or the operator."""

from __future__ import annotations

from . import admiral_role
from .agent_target import Target
from .errors import FleetError
from .grant_cli import quartermaster_name
from .paths import config_dir
from .policy import PolicyStore


def caller(io, target: Target, found: list, fleet: str, *, action: str) -> str:
    """Return an authorized caller; captains cannot run other captains."""
    pane = io.env.get("HERDR_PANE_ID") or ""
    if not pane:
        return "operator"
    who = next((seat for seat in found if seat.pane == pane), None)
    if who is None:
        raise FleetError(f"caller pane {pane} is not a live agent")
    if who.name.casefold() == target.name.casefold():
        raise FleetError("an agent may not act on itself")
    loaded = policy(io, fleet)
    quartermaster = named_quartermaster(loaded, io.env, io.home)
    permitted = who_else(target, captain_names(loaded))
    allowed = {name.casefold() for name in permitted}
    if quartermaster:
        allowed.add(quartermaster.casefold())
    admiral = admiral_role.name(loaded or {})
    if admiral:
        allowed.add(admiral.casefold())
    if who.name.casefold() in allowed:
        return who.name
    raise FleetError(refusal(permitted, quartermaster, action, target.name))


def policy(io, fleet: str) -> dict | None:
    """Return the fleet policy, or None when it is missing or unreadable."""
    store = PolicyStore(config_dir(io.env, io.home, fleet))
    if not store.exists():
        return None
    try:
        loaded = store.load()
    except FleetError:
        return None
    return loaded if isinstance(loaded, dict) else None


def named_quartermaster(loaded: dict | None, env, home) -> str | None:
    """Return the quartermaster name, or None when the policy names none and no single-fleet captain holds the role."""
    if not loaded:
        return None
    try:
        return quartermaster_name(loaded, env, home)
    except (KeyError, TypeError):
        return None


def captain_names(loaded: dict | None) -> list[str]:
    """Return captain names from the policy. Entries do not decide who the fleet's captains are."""
    captains = (loaded or {}).get("captains")
    if not isinstance(captains, list):
        return []
    return [str(captain["name"]) for captain in captains if isinstance(captain, dict) and captain.get("name")]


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


def refusal(permitted: list[str], quartermaster: str | None, action: str, name: str) -> str:
    """Return why this caller may not act."""
    who = f"the quartermaster ({quartermaster})" if quartermaster else "the quartermaster"
    if permitted:
        return f"only {permitted[0]}, {who}, or the operator may {action} {name}"
    return f"only {who} or the operator may {action} {name}"
