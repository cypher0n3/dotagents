"""Fleet task claims; callers hold the task file lock through this check and write."""

import os
import sys
from pathlib import Path

from . import fleet_config
from .mutations import wanted_status


def assignee_name(task: dict) -> str | None:
    """Return a scalar fleet assignee or an agent mapping's name, skipping humans."""
    value = task.get("assignee")
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and value.get("kind") == "agent":
        return value.get("agent_type")
    return None


def update_claim(task: dict, args, file_path: Path) -> list[str]:
    """Claim an assigned task at start; leaving in_progress for any status releases the claim."""
    status = wanted_status(args)
    assigned = assignee_name(task)
    if status is None or not (assigned or task.get("claimed_by")):
        return []
    if status != "in_progress" and not task.get("claimed_by"):
        return []
    config = fleet_config.load(os.environ, Path.cwd())
    if config.work_root is None:
        config = fleet_config.load(os.environ, file_path.resolve().parent)
    if config.work_root is None or not config.entries:
        if task.get("claimed_by"):
            raise ValueError(f"task is claimed by {task['claimed_by']!r}, and no fleet configuration was found "
                             "to check who may release it")
        return []
    problems = config.lane_problems()
    if problems:
        raise ValueError("; ".join(problems))
    try:
        caller = fleet_config.resolve_caller(config, os.environ, Path.cwd())
    except fleet_config.FleetConfigError as error:
        raise ValueError(str(error)) from error
    for note in caller.notes:
        print(note, file=sys.stderr)
    if caller.name is None:
        raise ValueError("cannot tell which agent you are; set AGENT_FLEET_AGENT, run in your herdr pane, "
                         "or run from your agent folder")
    actor = config.message_agent(caller.name)
    if status != "in_progress":
        return _release(task, config, actor)
    lane = config.entries[actor].get("lane")
    allowed = {actor.casefold(), str(lane or "").casefold()}
    if not assigned or assigned.casefold() not in allowed:
        raise ValueError(f"task is assigned to {assigned!r}, not {actor!r} or its lane")
    claimant = task.get("claimed_by")
    if claimant and claimant.casefold() != actor.casefold():
        raise ValueError(f"task is claimed by {claimant!r}; the captain must release it")
    task["claimed_by"] = actor
    return [f"claimed_by={actor}"]


def _release(task: dict, config, actor: str) -> list[str]:
    """Allow the claimant itself or its dispatching captain to release the claim."""
    claimant = task.get("claimed_by")
    if not claimant:
        return []
    try:
        captain = config.entries[config.message_agent(claimant)].get("captain")
    except fleet_config.FleetConfigError as error:
        raise ValueError(f"task is claimed by {claimant!r}, which is not an agent in the fleet configuration "
                         "(" + str(error) + "); add it back, or have an operator edit the claim out of the file"
                         ) from error
    allowed = {claimant.casefold(), str(captain or "").casefold()} - {""}
    if actor.casefold() not in allowed:
        who = f"{claimant!r} or captain {captain!r}" if captain else repr(claimant)
        raise ValueError(f"only {who} can release {claimant!r}'s claim")
    del task["claimed_by"]
    return ["claimed_by removed"]
