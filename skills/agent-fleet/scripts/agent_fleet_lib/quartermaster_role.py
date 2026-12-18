"""Shared host-scoped quartermaster role resolution (R-FLEET-030, R-FLEET-098, R-FLEET-143, R-FLEET-146)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import admiral_role
from .errors import FleetError
from .herdr import Herdr, HerdrUnavailable
from .paths import configured_fleets
from .policy import PolicyStore


@dataclass(frozen=True)
class Caller:
    """The resolved caller identity for a guarded action."""

    role: str
    name: str
    pane: str


def _shared_name(names: list[str | None]) -> str | None:
    """Return the first spelling when every reference names the same agent."""
    if not names or not all(isinstance(name, str) and name for name in names):
        return None
    return names[0] if len({name.casefold() for name in names}) == 1 else None


def named_pane(herdr: Herdr, name: str) -> str | None:
    """Resolve an agent name from the live list without changing opaque pane IDs."""
    found = [row for row in herdr.agents() if str(row.get("name") or "").casefold() == name.casefold()]
    if len(found) > 1:
        raise FleetError(f"ambiguous agent names: {', '.join(str(row.get('name')) for row in found)}")
    return found[0]["pane_id"] if found else None


def policy_quartermaster_name(policy: dict) -> str | None:
    """Return quartermaster.name, else the one quartermaster name every captain shares, else None."""
    name = (policy.get("quartermaster") or {}).get("name")
    if name:
        return str(name)
    names = [captain.get("quartermaster") for captain in policy.get("captains") or [] if isinstance(captain, dict)]
    return _shared_name(names)


def single_fleet_captain(policy: dict, env: Mapping[str, str], home: Path) -> str | None:
    """Resolve an explicit legacy resource-holder designation, without assigning it implicitly."""
    if policy_quartermaster_name(policy) is not None:
        return None
    if len(configured_fleets(env, home, adopt=False)) != 1:
        return None
    value = policy.get("quartermaster_captain")
    return str(value) if value else None


def resolve_role_holder(policy: dict, env: Mapping[str, str], home: Path) -> str | None:
    """Return the resource holder: quartermaster, covering admiral, or explicit legacy designation."""
    return policy_quartermaster_name(policy) or admiral_role.name(policy) or single_fleet_captain(policy, env, home)


def host_quartermaster_name(env: Mapping[str, str], home: Path) -> str | None:
    """Return the host's quartermaster role holder across configured fleets, or None."""
    fleets = configured_fleets(env, home, adopt=False)
    names: list[str] = []
    policies: list[dict] = []
    for _fleet, directory in fleets:
        try:
            pol = PolicyStore(directory).load_valid()
        except FleetError:
            continue
        policies.append(pol)
        name = resolve_role_holder(pol, env, home)
        if name:
            names.append(name)
    shared = _shared_name(names)
    if shared is not None:
        return shared
    if not names and len(fleets) == 1 and len(policies) == 1:
        return single_fleet_captain(policies[0], env, home)
    return None


def check_notes(policy: dict, env: Mapping[str, str], home: Path) -> list[str]:
    """Return quartermaster-role warnings for `fleet_monitor_policy.py check` (R-FLEET-146)."""
    if resolve_role_holder(policy, env, home) is not None:
        return []
    fleets = configured_fleets(env, home, adopt=False)
    captains = [captain for captain in policy.get("captains") or [] if isinstance(captain, dict)]
    if len(fleets) == 1 and len(captains) > 1 and not policy.get("quartermaster_captain"):
        return ["Warning: multiple captains and no quartermaster_captain set; "
                "no quartermaster or admiral is configured"]
    if len(fleets) >= 2:
        return ["Warning: multiple fleets configured without a quartermaster or admiral; a quartermaster is needed"]
    return []


def check_pane_caller(env: Mapping[str, str], herdr: Herdr, role_holder: str | None,
                      refusal_message: str) -> Caller:
    """Return Caller if operator (outside herdr) or live role_holder pane, else raise FleetError."""
    pane = env.get("HERDR_PANE_ID") or ""
    if not pane:
        return Caller(role="operator", name="operator", pane="outside herdr")
    refusal = FleetError(refusal_message)
    if role_holder is None:
        raise refusal
    try:
        seat_pane = named_pane(herdr, role_holder)
    except HerdrUnavailable as error:
        raise refusal from error
    if seat_pane != pane:
        raise refusal
    return Caller(role="quartermaster", name=role_holder, pane=pane)
