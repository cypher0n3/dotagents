"""Sender identity (spec: Fleet Roles, Sender Names and Fleet Identity)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from . import names
from .layout import FleetConfigError


@dataclass(frozen=True)
class Identity:
    """One sender's name, fleet, and optional job; only name and fleet identify it."""

    name: str
    fleet: str
    role: str | None = None

    @property
    def full(self) -> str:
        """Return the unambiguous full sender address."""
        return f"{self.name}@{self.fleet}"


def _parts(sender: str) -> tuple[str, str | None]:
    """Parse a bare name or a full name@fleet; refuse ambiguous separators."""
    parts = sender.split("@")
    if len(parts) > 2:
        raise FleetConfigError(f"invalid sender {sender!r}; use --from NAME or NAME@FLEET")
    names.require_name(parts[0])
    if len(parts) == 2:
        names.require_name(parts[1])
    return parts[0], parts[1].lower() if len(parts) == 2 else None


def _captain_workspace(config, seats: Sequence[Mapping]) -> str | None:
    """Derive the fleet's owning workspace from its configured captain seats."""
    captains = {name.casefold() for name, entry in config.entries.items() if entry.get("role") == "captain"}
    if not any("role" in entry for entry in config.entries.values()):
        captains = {name.casefold() for name in config.entries if name.casefold() == "captain"}
    workspaces = {str(row.get("workspace_id") or row.get("workspace") or
                      str(row.get("pane_id", "")).split(":", 1)[0]) for row in seats
                  if str(row.get("name", "")).casefold() in captains}
    if len(workspaces) > 1:
        raise FleetConfigError("several captain workspaces; set fleet or pass --from NAME@FLEET")
    return next(iter(workspaces), None)


def fleet_name(config, seat: Mapping | None, workspaces: Sequence[Mapping], workspace: str | None = None, *,
               seats: Sequence[Mapping] = ()) -> str | None:
    """Prefer a configured fleet name to the captain's (or caller's) workspace name."""
    if config.fleet or config.fleet_name:
        return config.fleet or config.fleet_name
    seat = seat or {}
    current = str(seat.get("workspace_id") or seat.get("workspace") or
                  str(seat.get("pane_id", "")).split(":", 1)[0])
    selected = workspace or _captain_workspace(config, seats) or current
    matches = [row for row in workspaces if str(row.get("id") or row.get("workspace_id")) == selected]
    if len(matches) != 1 or not matches[0].get("name"):
        return None
    fleet = str(matches[0]["name"]).lower()
    names.require_name(fleet)
    return fleet


def resolve(config, sender: str | None, seat: Mapping | None, workspaces: Sequence[Mapping], *,
            external: bool = False, workspace: str | None = None, seats: Sequence[Mapping] = ()) -> Identity:
    """Resolve an explicit or pane-derived sender, preserving the configured name's spelling."""
    if sender is None:
        pane_name = str((seat or {}).get("name") or "")
        matches = [name for name in config.entries if name.casefold() == pane_name.casefold()]
        if external or len(matches) != 1:
            raise FleetConfigError(f"pane {(seat or {}).get('pane_id', '?')} name {pane_name!r} has no unique "
                                   "configured agent; pass --from NAME@FLEET")
        sender = matches[0]
    name, fleet = _parts(sender)
    matches = [key for key in config.entries if key.casefold() == name.casefold()]
    if len(matches) > 1:
        raise FleetConfigError(f"ambiguous sender {name!r}; agent names differ only in case")
    name = matches[0] if matches else name
    if name.casefold().startswith("operator"):
        raise FleetConfigError(f"sender name {name!r} is reserved")
    if name.casefold() == "fleet-monitor" and not external:
        raise FleetConfigError("sender name fleet-monitor is reserved for --external-caller")
    fleet = fleet or fleet_name(config, seat, workspaces, workspace, seats=seats)
    if fleet is None:
        raise FleetConfigError("cannot derive fleet from the workspace; pass --from NAME@FLEET")
    names.require_name(fleet)
    return Identity(name, fleet, _role(config, name))


def _role(config, name: str) -> str | None:
    """Find the configured job, retaining only the established legacy name fallbacks."""
    role = config.entries.get(name, {}).get("role")
    if role is None and not any("role" in entry for entry in config.entries.values()):
        return {"captain": "captain", "envoy": "envoy"}.get(name.casefold())
    return role
