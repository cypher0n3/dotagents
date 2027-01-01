"""Fleet-qualified addresses for safe-send targets."""

from __future__ import annotations

import functools
import os
from dataclasses import replace
from pathlib import Path

from . import fleet_config
from .errors import SendError
from .exit_codes import EXIT_USAGE_ERROR
from .runner import list_agents, list_workspaces


class FleetSelection:
    """The fleet configuration one command reads, loaded on first use.

    The fleet is the configuration's own, else FLEET_MONITOR_FLEET (docs/specs/agent-mail.md, Sender Identity).
    A load that fails is not kept, so each caller reports the error with its own exit code.
    """

    @functools.cached_property
    def config(self) -> fleet_config.FleetConfig:
        """Return the selected configuration, with the daemon's fleet when the configuration names none."""
        config = fleet_config.load(os.environ, Path.cwd())
        selected = os.environ.get("FLEET_MONITOR_FLEET")
        return replace(config, fleet=selected) if selected and not (config.fleet or config.fleet_name) else config


def _configured_target(runner, name: str, fleet: str, agents: list[dict],
                       config: fleet_config.FleetConfig) -> list[dict] | None:
    """Resolve a configured fleet alias through its known agent and home, keeping ambiguity explicit."""
    configured = local_fleet(runner, config, None)
    if not configured or configured.casefold() != fleet.casefold():
        return None
    if config.entry_key(name) is None:
        return None
    by_home = [row for row in agents if str(row.get("name", "")).casefold() == name.casefold()
               and in_home(config, name, row)]
    return by_home or None


def in_home(config: fleet_config.FleetConfig, name: str, seat: dict) -> bool:
    """Return whether a live seat runs in the configured home of the agent named name, not a foreign namesake's."""
    key = config.entry_key(name)
    return bool(key and seat.get("cwd") and Path(seat["cwd"]).resolve() == config.planned_home(key).resolve())


def qualify(runner, target: str, agents: list[dict], fleet: FleetSelection) -> tuple[str, list[dict]]:
    """Restrict a name@fleet target to live agents in workspaces named by that fleet."""
    if "@" not in target:
        return target, agents
    parts = target.split("@")
    if len(parts) != 2 or not all(parts):
        raise SendError(EXIT_USAGE_ERROR, "use TARGET or TARGET@FLEET")
    name, label = parts
    try:
        configured = _configured_target(runner, name, label, agents, fleet.config)
    except fleet_config.FleetConfigError as error:
        raise SendError(EXIT_USAGE_ERROR, str(error)) from error
    if configured is not None:
        return name, configured
    ids, _ = fleet_config.resolve_labels(listed_labels(fleet.config, label), list_workspaces(runner))
    return name, [row for row in agents if fleet_config.workspace_of(row) in ids]


def listed_labels(config: fleet_config.FleetConfig, label: str) -> list[str]:
    """Return the workspace labels a fleet address covers: the configured fleet's listed ones, else the label itself."""
    fleet = config.fleet or config.fleet_name
    return list(config.workspaces) if config.workspaces and fleet and fleet.casefold() == label.casefold() else [label]


def local_fleet(runner, config, own_pane: str | None) -> str | None:
    """Identify the local fleet before applying local configuration requirements to a target."""
    if config.fleet or config.fleet_name:
        return config.fleet or config.fleet_name
    return fleet_config.fleet_name(config, {"pane_id": own_pane or ""}, list_workspaces(runner),
                                   seats=list_agents(runner))
