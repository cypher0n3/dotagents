"""Fleet task claims; callers hold the task file lock through this check and write."""

import os
import re
import sys
from pathlib import Path

from . import cli_tolerance, fleet_config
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
        return _unconfigured(task)
    return _claim_as_caller(task, status, assigned, config)


def _unconfigured(task: dict) -> list[str]:
    """Without a fleet configuration there is nothing to check, unless a claim needs it to release."""
    if task.get("claimed_by"):
        raise ValueError(f"task is claimed by {task['claimed_by']!r}, and no fleet configuration was found "
                         "to check who may release it")
    return []


def _claim_as_caller(task: dict, status: str, assigned: str | None, config) -> list[str]:
    """Claim or release the task as the caller the fleet configuration identifies, or as the operator."""
    try:
        caller = fleet_config.resolve_caller(config, os.environ, Path.cwd())
    except fleet_config.FleetConfigError as error:
        raise ValueError(str(error)) from error
    for note in caller.notes:
        print(note, file=sys.stderr)
    if caller.name is None:
        return _operator(task, status, os.environ, config)
    actor = config.message_agent(caller.name)
    lane = config.entries[actor].get("lane")
    _check_lanes(config, {actor, str(lane or ""), str(assigned or "")})
    if status != "in_progress":
        return _release(task, config, actor)
    allowed = {actor.casefold(), str(lane or "").casefold()}
    if not assigned:
        raise ValueError(f"task has no assignee; set one with update --assignee NAME, since it is claimed by "
                         f"{task.get('claimed_by')!r}")
    if assigned.casefold() not in allowed:
        raise ValueError(f"task is assigned to {assigned!r}, not {actor!r} or its lane")
    claimant = task.get("claimed_by")
    if claimant and claimant.casefold() != actor.casefold():
        raise ValueError(f"task is claimed by {claimant!r}; the captain must release it")
    task["claimed_by"] = actor
    task.pop("released_by", None)
    return [f"claimed_by={actor}"]


def _check_lanes(config, mine: set[str]) -> None:
    """Refuse a fleet configuration problem that names the caller, its lane, or the assigned name; note the rest."""
    names = [re.escape(name.casefold()) for name in mine if name]
    own = re.compile(r"(?<![\w-])(?:" + "|".join(names) + r")(?![\w-])") if names else None
    others = []
    for problem in config.lane_problems():
        if own is not None and own.search(problem.casefold()):
            raise ValueError(problem)
        others.append(problem)
    for problem in others:
        cli_tolerance.note_fix(sys.stderr, f"fleet configuration problem outside your lane: {problem}")


def _operator(task: dict, status: str, env, config) -> list[str]:
    """Let a caller that no source identifies act as the operator, but only from outside herdr and the agents.

    The operator starts without a claim and releases any claim, recording `released_by: operator` on the task.
    """
    named = env.get("AGENT_FLEET_AGENT", "").strip()
    if named:
        raise ValueError(f"AGENT_FLEET_AGENT names {named!r}, which is not in the agents map; fix it or unset it "
                         "to act as the operator")
    if env.get("HERDR_PANE_ID", "").strip() or env.get("HERDR_ENV") == "1" or _under_agents(config):
        raise ValueError("cannot tell which agent you are; set AGENT_FLEET_AGENT, run in your herdr pane, "
                         "or run from your agent folder")
    cli_tolerance.note_fix(sys.stderr, "no agent identity found; acting as the operator")
    for problem in config.lane_problems():
        cli_tolerance.note_fix(sys.stderr, f"fleet configuration problem: {problem}")
    if status == "in_progress" or "claimed_by" not in task:
        return []
    del task["claimed_by"]
    task["released_by"] = "operator"
    return ["claimed_by removed", "released_by=operator"]


def _under_agents(config) -> bool:
    """Return whether the working directory is inside the fleet's agents directory."""
    return Path.cwd().resolve().is_relative_to(config.root_dir().resolve())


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
