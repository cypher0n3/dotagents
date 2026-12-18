"""Fleet-qualified addresses for safe-send targets."""

from __future__ import annotations

import os
from pathlib import Path

from . import fleet_config
from .errors import SendError
from .exit_codes import EXIT_USAGE_ERROR


def _configured_target(runner, name: str, fleet: str, agents: list[dict]) -> list[dict] | None:
    """Resolve a configured fleet alias through its known agent and home, keeping ambiguity explicit."""
    config = fleet_config.load(os.environ, Path.cwd())
    configured = local_fleet(runner, config, None)
    if not configured or configured.casefold() != fleet.casefold():
        return None
    key = next((key for key in config.entries if key.casefold() == name.casefold()), None)
    if key is None:
        return None
    matches = [row for row in agents if str(row.get("name", "")).casefold() == name.casefold()]
    home = config.home(key).resolve()
    by_home = [row for row in matches if row.get("cwd") and Path(row["cwd"]).resolve() == home]
    return by_home or None


def qualify(runner, target: str, agents: list[dict]) -> tuple[str, list[dict]]:
    """Restrict a name@fleet target to live agents in workspaces named by that fleet."""
    if "@" not in target:
        return target, agents
    parts = target.split("@")
    if len(parts) != 2 or not all(parts):
        raise SendError(EXIT_USAGE_ERROR, "use TARGET or TARGET@FLEET")
    name, fleet = parts
    try:
        configured = _configured_target(runner, name, fleet, agents)
    except fleet_config.FleetConfigError as error:
        raise SendError(EXIT_USAGE_ERROR, str(error)) from error
    if configured is not None:
        return name, configured
    result = runner.run(["workspace", "list"]).get("result", {})
    workspaces = result.get("workspaces", []) if isinstance(result, dict) else result
    ids = {str(row.get("id") or row.get("workspace_id")) for row in workspaces
           if str(row.get("name", "")).casefold() == fleet.casefold()}
    return name, [row for row in agents if str(row.get("workspace_id") or row.get("workspace") or
                                               str(row.get("pane_id", "")).split(":", 1)[0]) in ids]


def local_fleet(runner, config, own_pane: str | None) -> str | None:
    """Identify the local fleet before applying local configuration requirements to a target."""
    if config.fleet or config.fleet_name:
        return config.fleet or config.fleet_name
    result = runner.run(["workspace", "list"]).get("result", {})
    workspaces = result.get("workspaces", []) if isinstance(result, dict) else result
    seats = runner.run(["agent", "list"]).get("result", {}).get("agents", [])
    return fleet_config.fleet_name(config, {"pane_id": own_pane or ""}, workspaces, seats=seats)
