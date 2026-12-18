"""Role and lifetime rules for live fleet seats."""

from __future__ import annotations

import copy
from dataclasses import replace

from fleet_config import unique_named
from fleet_config.registration import ephemeral

from . import board
from .errors import FleetError


def entry_for(entries: dict, name: str) -> dict:
    """Find a configured entry without changing its spelling or treating a role as a name."""
    key = unique_named(entries, name, error=FleetError)
    return entries[key] if key is not None else {}


def ephemeral_seat(entries: dict, name: str, kind: str) -> bool:
    """Apply the detected-agent exclusion only to names absent from the configuration."""
    return unique_named(entries, name, error=FleetError) is None and ephemeral(name, kind)


def durable_state(state: dict, configured: dict[str, dict]) -> dict:
    """Copy durable daemon state while leaving ephemeral hang observations only in memory."""
    result = copy.deepcopy(state)
    for captain, record in result.get("captains", {}).items():
        agents = record.get("agents", {})
        record["agents"] = {name: entry for name, entry in agents.items()
                            if not ephemeral_seat(configured.get(captain, {}), name, str(entry.get("kind", "")))}
    return result


def watch_names(entries: dict, watched: list[str], captain: str) -> list[str]:
    """Include persistent watchers and omit on-call agents from missing-pane checks."""
    selected = {name.casefold(): name for name in watched}
    for name, entry in entries.items():
        owner = str(entry.get("captain") or captain)
        if entry.get("role") == "watcher" and owner.casefold() == captain.casefold():
            selected.setdefault(name.casefold(), name)
    return [name for name in selected.values() if entry_for(entries, name).get("lifetime") != "on-call"]


def hang_agents(entries: dict, agents: list, tasks: list[dict]) -> list:
    """Ignore watchers waiting for events, but retain actual blocks and stops during assigned work."""
    active = {board.assignee_name(task).casefold() for task in tasks if board.status(task) == "in_progress"}
    result = []
    for agent in agents:
        if entry_for(entries, agent.key).get("role") != "watcher":
            result.append(agent)
            continue
        if agent.key.casefold() not in active and agent.state != "blocked":
            continue
        stopped = agent.state in ("idle", "done")
        result.append(replace(agent, state="blocked") if stopped else agent)
    return result
