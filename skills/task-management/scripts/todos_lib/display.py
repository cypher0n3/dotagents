"""Printing tasks for list and show."""

from typing import Any

from . import refs
from .models import Todo, parse_datetime, parse_todo


def task_line(todo: Todo, prefix: str) -> str:
    """Return the status, priority, ID, and assignee line, then the title, without a final line break."""
    status_marker = {"blocked": "⚠", "done": "✓", "cancelled": "✗"}.get(todo.status, "○")
    return (f"{prefix}{status_marker} [{todo.priority:8}] {todo.status:12} {todo.id:20} ({todo.assignee_display})\n"
            f"{prefix}  {todo.title}")


def print_task_line(todo: Todo, prefix: str) -> None:
    """Print the status, priority, ID, and assignee line, then the title."""
    print(task_line(todo, prefix))


def print_task_tree(task: dict[str, Any], indent: int = 0, show_subtasks: bool = True,
                    refs_shown: tuple[list, Any] = ([], None)) -> None:
    """Print a task's fields, then its subtasks indented one level deeper.

    refs_shown holds the refs the task inherits, printed for it alone, and the settings that give links.
    """
    todo = parse_todo(task)
    prefix = "  " * indent
    print_task_line(todo, prefix)

    _print_task_metadata(task, todo, prefix, refs_shown)
    _print_task_files(task, prefix)

    if show_subtasks and "subtasks" in task:
        for subtask in task["subtasks"]:
            print()
            print_task_tree(subtask, indent + 1, refs_shown=([], refs_shown[1]))


def _print_task_metadata(task: dict[str, Any], todo: Todo, prefix: str, refs_shown: tuple[list, Any]) -> None:
    """Print each optional field that is set."""
    if "description" in task:
        print(f"{prefix}  Description: {task['description']}")
    if todo.blocked_reason:
        print(f"{prefix}  BLOCKED: {todo.blocked_reason}")
    if task.get("depends_on"):
        print(f"{prefix}  Depends on: {', '.join(task['depends_on'])}")
    if task.get("acceptance_criteria"):
        print(f"{prefix}  Acceptance criteria:")
        for criterion in task["acceptance_criteria"]:
            print(f"{prefix}    - {criterion}")
    if task.get("tags"):
        print(f"{prefix}  Tags: {', '.join(task['tags'])}")
    if task.get("repos"):
        print(f"{prefix}  Repos: {', '.join(task['repos'])}")
    _print_refs(refs.effective(task, refs_shown[0]), refs_shown[1], prefix)
    if task.get("lands_together"):
        print(f"{prefix}  Lands together: Yes")
    if task.get("claimed_by"):
        print(f"{prefix}  Claimed by: {task['claimed_by']}")
    if "due" in task:
        print(f"{prefix}  Due: {task['due']}")
    assignee = task.get("assignee", {})
    if isinstance(assignee, dict) and assignee.get("requires_human_review"):
        print(f"{prefix}  Requires human review: Yes")
    if todo.created:
        print(f"{prefix}  Created: {todo.created.isoformat()}")
    if "historical" in task:
        print(f"{prefix}  Historical: recorded {task['recorded_at']}")
    if "completed" in task:
        completed = parse_datetime(task["completed"])
        if completed:
            print(f"{prefix}  Completed: {completed.isoformat()}")
    if task.get("status_history"):
        print(f"{prefix}  Status history:")
        for change in task["status_history"]:
            print(f"{prefix}    - {change['status']} at {change['at']} (historical, recorded {change['recorded_at']})")


def _print_refs(held: list[tuple[dict, str | None]], settings: Any, prefix: str) -> None:
    """Print each ref as KIND[@TRACKER]:ID, then its link, then (from PARENT) when inherited."""
    if not held:
        return
    print(f"{prefix}  Refs:")
    for ref, holder in held:
        found = refs.link(ref, settings) if settings is not None else None
        parts = [refs.label(ref), found, f"(from {holder})" if holder else None]
        print(f"{prefix}    - {' '.join(part for part in parts if part)}")


def _print_task_files(task: dict[str, Any], prefix: str) -> None:
    """Print file entries as 'path (op) -> renamed_to: reason'."""
    if not task.get("files"):
        return
    print(f"{prefix}  Files:")
    for entry in task["files"]:
        line = f"{entry['path']} ({entry['op']})"
        if entry.get("renamed_to"):
            line += f" -> {entry['renamed_to']}"
        if entry.get("reason"):
            line += f": {entry['reason']}"
        print(f"{prefix}    - {line}")
