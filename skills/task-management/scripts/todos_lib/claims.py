"""Fleet task claims; callers hold the task file lock through this check and write."""

import os
from pathlib import Path

from . import fleet_config


def assignee_name(task: dict) -> str | None:
    """Return a scalar fleet assignee or an agent mapping's name, skipping humans."""
    value = task.get("assignee")
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and value.get("kind") == "agent":
        return value.get("agent_type")
    return None


def update_claim(task: dict, args, file_path: Path) -> list[str]:
    """Claim an assigned task at start or release it on the dispatching captain's pending update."""
    status = getattr(args, "status", None)
    assigned = assignee_name(task)
    if status not in ("in_progress", "pending") or not (assigned or task.get("claimed_by")):
        return []
    config = fleet_config.load(os.environ, Path.cwd())
    if config.work_root is None:
        config = fleet_config.load(os.environ, file_path.resolve().parent)
    if config.work_root is None or not config.entries:
        return []
    problems = config.lane_problems()
    if problems:
        raise ValueError("; ".join(problems))
    identity = config.infer_agent(Path.cwd())
    if identity is None:
        raise ValueError("run from your agent folder to claim or release a fleet task")
    actor = config.message_agent(identity)
    if status == "pending":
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
    """Allow only the claimant's dispatching captain to release the claim."""
    claimant = task.get("claimed_by")
    if not claimant:
        return []
    captain = config.entries[config.message_agent(claimant)].get("captain")
    if actor.casefold() != str(captain or "").casefold():
        raise ValueError(f"only captain {captain!r} can release {claimant!r}'s claim")
    del task["claimed_by"]
    return ["claimed_by removed"]
