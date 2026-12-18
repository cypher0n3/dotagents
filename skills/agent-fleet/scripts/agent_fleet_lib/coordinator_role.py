"""Shared host-scoped coordinator role resolution (R-FLEET-030, R-FLEET-098, R-FLEET-143, R-FLEET-146)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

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


def policy_coordinator_name(policy: dict) -> str | None:
    """Return coordinator.name, else the one coordinator name every lead shares, else None."""
    name = (policy.get("coordinator") or {}).get("name")
    if name:
        return str(name)
    names = [lead.get("coordinator") for lead in policy.get("leads") or [] if isinstance(lead, dict)]
    return _shared_name(names)


def single_fleet_lead(policy: dict, env: Mapping[str, str], home: Path) -> str | None:
    """Return the lead holding the coordinator role on a single-fleet host with no coordinator, else None."""
    if policy_coordinator_name(policy) is not None:
        return None
    if len(configured_fleets(env, home, adopt=False)) != 1:
        return None
    leads = [lead for lead in policy.get("leads") or [] if isinstance(lead, dict)]
    if len(leads) == 1:
        return str(leads[0]["name"])
    coord_lead = policy.get("coordinator_lead")
    return str(coord_lead) if coord_lead else None


def resolve_role_holder(policy: dict, env: Mapping[str, str], home: Path) -> str | None:
    """Return the explicit coordinator name, else the single-fleet coordinator lead, else None."""
    return policy_coordinator_name(policy) or single_fleet_lead(policy, env, home)


def host_coordinator_name(env: Mapping[str, str], home: Path) -> str | None:
    """Return the host's coordinator role holder across configured fleets, or None."""
    fleets = configured_fleets(env, home, adopt=False)
    names: list[str] = []
    policies: list[dict] = []
    for _fleet, directory in fleets:
        try:
            pol = PolicyStore(directory).load_valid()
        except FleetError:
            continue
        policies.append(pol)
        name = policy_coordinator_name(pol)
        if name:
            names.append(name)
    shared = _shared_name(names)
    if shared is not None:
        return shared
    if not names and len(fleets) == 1 and len(policies) == 1:
        return single_fleet_lead(policies[0], env, home)
    return None


def check_notes(policy: dict, env: Mapping[str, str], home: Path) -> list[str]:
    """Return coordinator-role warnings for `fleet_monitor_policy.py check` (R-FLEET-146)."""
    if policy_coordinator_name(policy) is not None:
        return []
    fleets = configured_fleets(env, home, adopt=False)
    leads = [lead for lead in policy.get("leads") or [] if isinstance(lead, dict)]
    if len(fleets) == 1 and len(leads) > 1 and not policy.get("coordinator_lead"):
        return ["Warning: multiple leads and no coordinator_lead set; no lead holds the coordinator role"]
    if len(fleets) >= 2:
        return ["Warning: multiple fleets configured without a coordinator; a coordinator is needed"]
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
    return Caller(role="coordinator", name=role_holder, pane=pane)
