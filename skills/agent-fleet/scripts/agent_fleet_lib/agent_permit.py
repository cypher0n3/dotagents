"""Who may run an agent action: a lead, the coordinator, or the operator."""

from __future__ import annotations

from .agent_target import Target
from .errors import FleetError
from .grant_cli import coordinator_name
from .paths import config_dir
from .policy import PolicyStore


def caller(io, target: Target, found: list, fleet: str, *, action: str) -> str:
    """Return the caller. A lead, the coordinator, or the operator may act; a lead is not run by another agent."""
    pane = io.env.get("HERDR_PANE_ID") or ""
    if not pane:
        return "operator"
    who = next((seat for seat in found if seat.pane == pane), None)
    if who is None:
        raise FleetError(f"caller pane {pane} is not a live agent")
    if who.name.casefold() == target.name.casefold():
        raise FleetError("an agent may not act on itself")
    loaded = policy(io, fleet)
    coordinator = named_coordinator(loaded, io.env, io.home)
    permitted = who_else(target, lead_names(loaded))
    allowed = {name.casefold() for name in permitted}
    if coordinator:
        allowed.add(coordinator.casefold())
    if who.name.casefold() in allowed:
        return who.name
    raise FleetError(refusal(permitted, coordinator, action, target.name))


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


def named_coordinator(loaded: dict | None, env, home) -> str | None:
    """Return the coordinator name, or None when the policy names none and no single-fleet lead holds the role."""
    if not loaded:
        return None
    try:
        return coordinator_name(loaded, env, home)
    except (KeyError, TypeError):
        return None


def lead_names(loaded: dict | None) -> list[str]:
    """Return lead names from the policy. Entries do not decide who the fleet's leads are."""
    leads = (loaded or {}).get("leads")
    if not isinstance(leads, list):
        return []
    return [str(lead["name"]) for lead in leads if isinstance(lead, dict) and lead.get("name")]


def who_else(target: Target, leads: list[str]) -> list[str]:
    """Return who may act besides the coordinator and the operator.

    An entry with no lead belongs to the fleet's one lead. A lead, and an entry with no lead in a
    multi-lead fleet, stays with the coordinator or the operator.
    """
    folded = {lead.casefold() for lead in leads}
    if target.name.casefold() in folded:
        return []
    if not target.entry.get("lead"):
        return list(leads) if len(leads) == 1 else []
    return [str(target.entry["lead"])]


def refusal(permitted: list[str], coordinator: str | None, action: str, name: str) -> str:
    """Return why this caller may not act."""
    who = f"the coordinator ({coordinator})" if coordinator else "the coordinator"
    if permitted:
        return f"only {permitted[0]}, {who}, or the operator may {action} {name}"
    return f"only {who} or the operator may {action} {name}"
