"""Task-board reads: open, actionable, blocked, and unstarted pool tasks (spec: Fleet Monitor Daemon)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from . import yaml_lite
from .errors import FleetError
from .yamlio import load_mapping, plain

CLOSED = frozenset({"done", "cancelled"})
POOL_TAG = "pool"


class BoardUnparsable(FleetError):
    """The board exists but does not parse as a task-management file."""


def load_board(path: Path) -> list[dict]:
    """Return the top-level todos of a task-management file as plain dicts.

    A missing file is a FleetError; a file that does not parse, or whose todos are not a list of mappings, is
    BoardUnparsable.
    """
    if not path.is_file():
        raise FleetError(f"todo board unreadable: {path} does not exist")
    try:
        todos = plain(load_mapping(path).get("todos") or [])
    except FleetError as error:
        raise BoardUnparsable(f"todo board unparsable: {error}") from error
    if not isinstance(todos, list) or not all(isinstance(task, dict) for task in todos):
        raise BoardUnparsable(f"todo board unparsable: todos in {path} must be a list of mappings")
    return todos


def good_path(path: Path) -> Path:
    """Return the board's last good copy, which the checked writer keeps in the user's state directory."""
    return yaml_lite.checked.good_path(path)


def load_board_or_good(path: Path) -> tuple[list[dict], str]:
    """Return the board's todos and, when they came from the last good copy, why the board itself did not parse.

    Spec: Board and State Writes.

    A board that does not parse falls back to its last good copy, or to a legacy <name>.good beside it; with no
    good copy that parses, the original BoardUnparsable is raised.
    """
    try:
        return load_board(path), ""
    except BoardUnparsable as error:
        good = yaml_lite.checked.readable_good_path(path)
        try:
            return load_board(good), str(error)
        except FleetError:
            raise error from None


def status(task: dict) -> str:
    """Return the task's status; a task with none counts as pending."""
    return str(task.get("status") or "pending")


def assignee(task: dict) -> dict:
    """Return the task's assignee mapping, or an empty one."""
    value = task.get("assignee")
    if isinstance(value, str):
        return {"kind": "agent", "agent_type": value}
    return value if isinstance(value, dict) else {}


def assignee_name(task: dict) -> str:
    """Return the human name or agent_type the task is assigned to."""
    who = assignee(task)
    return str(who.get("name") or who.get("agent_type") or "")


def is_open(task: dict) -> bool:
    """Return whether the task is not done or cancelled."""
    return status(task) not in CLOSED


def tags_of(task: dict) -> tuple[list[str], bool]:
    """Return the task's tags and whether they are malformed (spec: Board Tag Handling).

    Malformed tags, a present value that is not a list of strings, read as no tags.
    """
    value = task.get("tags")
    if value is None:
        return [], False
    if not isinstance(value, list) or not all(isinstance(tag, str) for tag in value):
        return [], True
    return value, False


def malformed_tag_warnings(tasks: Iterable[dict]) -> list[str]:
    """Return one wake warning per open task whose tags are malformed; closed tasks are ignored."""
    return [f"malformed-tags: {task.get('id')!r}" for task in tasks if is_open(task) and tags_of(task)[1]]


def is_unstarted_pool(task: dict) -> bool:
    """Return whether the task is an open pool unit with no assignee."""
    return is_open(task) and POOL_TAG in tags_of(task)[0] and not assignee(task)


def actionable(tasks: Iterable[dict], statuses: list[str], assignee_kinds: list[str]) -> list[dict]:
    """Return tasks with an actionable status and assignee kind; blocked never counts."""
    return [task for task in tasks
            if status(task) in statuses and status(task) != "blocked"
            and assignee(task).get("kind") in assignee_kinds]


def blocked(tasks: Iterable[dict]) -> list[dict]:
    """Return tasks with status blocked, any assignee kind."""
    return [task for task in tasks if status(task) == "blocked"]
