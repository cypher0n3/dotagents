"""Resolve the resource holder's policy and budget history (Fleet Budget: Tool and Files, Pools in Policy)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import admiral_role, budget, eventlog, quartermaster_role
from .errors import FleetError
from .paths import configured_fleets, find_config_dir, state_dir
from .policy import PolicyStore, require_valid


@dataclass(frozen=True)
class Context:
    """The unique resource policy and the one event log for all its budget pools."""

    fleet: str
    policy: dict
    log: Path
    pools: list[dict]


def resolve(fleet: str, env: Mapping[str, str], home: Path) -> Context:
    """Find the named quartermaster's own policy, including an admiral who holds those duties."""
    requested = PolicyStore(find_config_dir(env, home, fleet)).load_valid()
    name = quartermaster_role.resolve_role_holder(requested, env, home)
    candidates = []
    configured = configured_fleets(env, home)
    for candidate, directory in configured:
        policy = PolicyStore(directory).load_valid()
        holder = (policy.get("quartermaster") or {}).get("name")
        if not holder:
            holder = admiral_role.name(policy)
        if name and holder and name.casefold() == holder.casefold():
            candidates.append((candidate, policy))
    if len(candidates) != 1:
        matches = ", ".join(candidate for candidate, _ in candidates) or "none"
        searched = ", ".join(candidate for candidate, _ in configured) or "none"
        raise FleetError(f"expected one policy for quartermaster {name or 'not configured'}; "
                         f"candidates: {matches}; searched: {searched}")
    candidate, policy = candidates[0]
    combined = copy.deepcopy(policy)
    declarations = {pool["name"]: pool for pool in budget.pools(combined)}
    for pool in declarations.values():
        if "meter" not in pool:
            raise FleetError(f"quartermaster pool {pool['name']!r} must declare a meter")
    for reference in budget.pools(requested):
        name = reference["name"]
        if name not in declarations:
            available = ", ".join(declarations) or "none"
            raise FleetError(f"no budget pool named {name!r} in quartermaster policy {candidate}; "
                             f"available: {available}")
        if "fleet_override" in reference:
            declarations[name]["fleet_override"] = reference["fleet_override"]
    require_valid(combined, f"resolved budget for {fleet}")
    return Context(candidate, policy, state_dir(env, home, candidate) / eventlog.EVENT_LOG,
                   budget.pools(combined))


def entries(path: Path) -> list[str]:
    """Read the resource holder's event log, with a missing log treated as empty."""
    return eventlog.read_retained(path)
