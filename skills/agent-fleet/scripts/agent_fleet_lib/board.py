"""Task-board reads: open, actionable, blocked, and unstarted pool tasks (spec: Leader-Wake Daemon, R2)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from .errors import FleetError
from .yamlio import load_mapping, plain

CLOSED = frozenset({"done", "cancelled"})
POOL_TAG = "pool"


def load_board(path: Path) -> list[dict]:
    """Return the top-level todos of a task-management file as plain dicts."""
    if not path.is_file():
        raise FleetError(f"todo board unreadable: {path} does not exist")
    todos = plain(load_mapping(path).get("todos") or [])
    if not isinstance(todos, list) or not all(isinstance(task, dict) for task in todos):
        raise FleetError(f"todo board unreadable: todos in {path} must be a list of mappings")
    return todos


def status(task: dict) -> str:
    """Return the task's status; a task with none counts as pending."""
    return str(task.get("status") or "pending")


def assignee(task: dict) -> dict:
    """Return the task's assignee mapping, or an empty one."""
    value = task.get("assignee")
    return value if isinstance(value, dict) else {}


def assignee_name(task: dict) -> str:
    """Return the human name or agent_type the task is assigned to."""
    who = assignee(task)
    return str(who.get("name") or who.get("agent_type") or "")


def is_open(task: dict) -> bool:
    """Return whether the task is not done or cancelled."""
    return status(task) not in CLOSED


def is_unstarted_pool(task: dict) -> bool:
    """Return whether the task is an open pool unit with no assignee (Q10)."""
    return is_open(task) and POOL_TAG in (task.get("tags") or []) and not assignee(task)


def actionable(tasks: Iterable[dict], statuses: list[str], assignee_kinds: list[str]) -> list[dict]:
    """Return tasks with an actionable status and assignee kind; blocked never counts (R2 A)."""
    return [task for task in tasks
            if status(task) in statuses and status(task) != "blocked"
            and assignee(task).get("kind") in assignee_kinds]


def blocked(tasks: Iterable[dict]) -> list[dict]:
    """Return tasks with status blocked, any assignee kind."""
    return [task for task in tasks if status(task) == "blocked"]
