"""Live pool members and their captains (Fleet Budget: Stops and Breaches, Jumps)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import captain_spaces, fleet_scope, kinds, paths, quartermaster_role, watchlist
from .herdr import DEFAULT_STATE_FIELD, Herdr, Seat, seats
from .policy import PolicyStore
from .workroot import config_for


def unique(names: list[str]) -> list[str]:
    """Keep each recipient once, with its first spelling and order."""
    found = {}
    for name in names:
        if name:
            found.setdefault(name.casefold(), name)
    return list(found.values())


@dataclass
class Audience:
    """One fresh host-wide herdr snapshot, with the hang watch's captain attribution."""

    live: list[Seat]
    captains: dict[str, list[str]]
    fleets: dict[str, set[str]]
    reserved: set[str]
    profiles: dict
    holder: str
    models: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def members(self, pool: dict, scope: str = "", excluded: set[str] | None = None) -> list[Seat]:
        """Match the whole name and kind together in each member rule, excluding every lead."""
        reserved = self.reserved | {name.casefold() for name in pool.get("coordinators", [])}
        return [seat for seat in self.live if seat.name and seat.name.casefold() not in reserved
                and (not scope or scope in self.fleets.get(seat.name.casefold(), set()))
                and not (self.fleets.get(seat.name.casefold(), set()) & (excluded or set()))
                and any(_matches(seat, rule) for rule in pool.get("members", []))]

    def stop(self, pool: dict, scope: str = "", excluded: set[str] | None = None) -> list[str]:
        """Send workers, their captains, and every live coordinator the stop, even with no working member."""
        working = [seat for seat in self.members(pool, scope, excluded) if seat.state == "working"]
        live = {seat.name.casefold(): seat.name for seat in self.live}
        coordinators = [live[name.casefold()] for name in pool.get("coordinators", []) if name.casefold() in live]
        return unique([*[seat.name for seat in working], *self.leads(working), *coordinators, self.holder])

    def stop_workers(self, pool: dict, scope: str = "", excluded: set[str] | None = None) -> list[str]:
        """Return the working member seats a stop tells to finish their unit, or none with stop_mode hard."""
        if pool.get("stop_mode") == "hard":
            return []
        return unique([seat.name for seat in self.members(pool, scope, excluded) if seat.state == "working"])

    def leads(self, members: list[Seat]) -> list[str]:
        """Return the hang watch captain of each member, retaining absent captains for a missing outcome."""
        return unique([name for seat in members for name in self.captains.get(seat.name.casefold(), [])])

    def spill(self, pool: dict) -> list[str]:
        """Return the quartermaster and the captains of working seats on the pool's models."""
        models = set(pool.get("models", []))
        working = [seat for seat in self.live if seat.state == "working" and seat.name.casefold() not in self.reserved
                   and self.models.get(seat.name.casefold()) in models]
        return unique([self.holder, *self.leads(working)])

    def jumps(self, pool: dict) -> list[str]:
        """Attribute jumps to working members, or every live member when none is working, except on a shared pool."""
        members = self.members(pool)
        working = [seat for seat in members if seat.state == "working"]
        return unique([self.holder, *self.leads(working or ([] if pool.get("shared") else members))])


def _matches(seat: Seat, rule: dict) -> bool:
    return matches_member(rule, seat.name, seat.kind)


def matches_member(rule: dict, name: str, kind: str) -> bool:
    """Match one members entry on the whole name and the agent kind together (Fleet Budget, Pools in Policy)."""
    return (bool(rule) and ("name_pattern" not in rule or re.fullmatch(rule["name_pattern"], name) is not None)
            and ("agent_kind" not in rule or rule["agent_kind"] == kind))


def read(policy: dict, env: Mapping[str, str], home: Path, herdr: Herdr) -> Audience:
    """Read all fleet policies and watch lists so a foreign lead is never treated as a worker."""
    configured = [(name, directory, PolicyStore(directory).load_valid())
                  for name, directory in paths.configured_fleets(env, home)]
    reserved = set()
    for _, _, item in configured:
        reserved.update(name.casefold() for name in fleet_scope.reserved_names(item))
        holder = quartermaster_role.resolve_role_holder(item, env, home)
        if holder:
            reserved.add(holder.casefold())
    # The watch's own holder is a lead even with no captains (Fleet Budget, Budget-Only Policies).
    own = quartermaster_role.resolve_role_holder(policy, env, home)
    if own:
        reserved.add(own.casefold())
    raw = herdr.agents()
    live = seats(raw, kinds.load_kinds(None))
    profiles = {}
    captains: dict[str, list[str]] = {}
    fleets: dict[str, set[str]] = {}
    models: dict[str, str] = {}
    notes = captain_spaces.Notes()
    spaces = captain_spaces.Rows(herdr.workspaces)
    for fleet, directory, item in configured:
        watch = watchlist.load_watch(directory / "hang_watch.yaml")
        workers = captain_spaces.watched(item["captains"], spaces, notes)
        for captain in item["captains"]:
            work = Path(captain["work_area"])
            config = config_for({**env, "FLEET_MONITOR_FLEET": fleet}, work, work_root=work)
            agent_kinds = kinds.load_kinds(config.kinds)
            models.update({name.casefold(): entry["model"] for name, entry in config.entries.items()
                           if "model" in entry})
            for seat in live:
                if seat.workspace == captain["workspace_id"]:
                    profiles.setdefault(seat.pane, agent_kinds.get(seat.kind, {}))
            for member in fleet_scope.captain_scope(
                    live, captain, watch, reserved, workers=workers[captain["name"]]):
                profiles[member.pane] = agent_kinds.get(member.kind, {})
                captains.setdefault(member.name.casefold(), []).append(captain["name"])
                fleets.setdefault(member.name.casefold(), set()).add(fleet)
    rows = {str(row["pane_id"]): row for row in raw}
    live = [replace(seat, state=str(rows[seat.pane].get(profiles.get(seat.pane, {}).get(
        "state_field", DEFAULT_STATE_FIELD)) or "unknown")) for seat in live]
    return Audience(live, captains, fleets, reserved, profiles, own or "", models, list(dict.fromkeys(notes)))
