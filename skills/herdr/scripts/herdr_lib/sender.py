"""Resolve sender identities for safe-send without accepting a typed role."""

from __future__ import annotations

from . import fleet_config
from .address import FleetSelection
from .errors import SendError
from .exit_codes import EXIT_USAGE_ERROR
from .runner import list_agents, list_workspaces


def _seat(seats: list[dict], own_pane: str | None, target: str, external: bool) -> dict | None:
    """Find the caller's pane, or an external caller's target workspace."""
    pane = target if external else own_pane
    found = next((row for row in seats if row.get("pane_id") == pane), None)
    return found or ({"pane_id": pane} if pane else None)


def _live_context(runner, config, name: str | None) -> tuple[list[dict], list[dict]]:
    """Read live state only when an identity cannot be resolved from explicit values."""
    needs_fleet = not (config.fleet or config.fleet_name) and (name is None or "@" not in name)
    seats = list_agents(runner) if needs_fleet or name is None else []
    if not needs_fleet:
        return seats, []
    return seats, list_workspaces(runner)


def resolve_sender(runner, name: str | None, own_pane: str | None, *, external: bool, target: str,
                   fleet: FleetSelection | None = None):
    """Use the selected configuration and live workspace names to identify a sender."""
    try:
        config = (fleet or FleetSelection()).config
        seats, workspaces = _live_context(runner, config, name)
        seat = _seat(seats, own_pane, target, external)
        return fleet_config.resolve_identity(config, name, seat, workspaces, external=external,
                                             seats=seats)
    except fleet_config.FleetConfigError as error:
        raise SendError(EXIT_USAGE_ERROR, str(error)) from error
