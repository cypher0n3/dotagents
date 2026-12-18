"""The list and show commands."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .display import print_task_line, print_task_tree
from .loading import load_view
from .models import OPEN_STATUSES, TaskFilters, Todo, parse_todo, priority_sort_key, require_task


def list_todos(
    file_path: Path, kind_filter: str, *, status_filter: str | None = None,
    priority_filter: str | None = None, tag_filter: str | None = None, repo_filter: str | None = None,
) -> int:
    """List tasks matching the filters; only open tasks unless a status is given."""
    data = load_view(file_path)
    filters = TaskFilters(kind=kind_filter, status=status_filter, priority=priority_filter, tag=tag_filter,
                          repo=repo_filter)
    todos: list[Todo] = []
    _collect_tasks(data["todos"], filters, todos)
    todos.sort(key=lambda t: (
        priority_sort_key(t.priority),
        t.created if t.created else datetime.max.replace(tzinfo=timezone.utc),
        t.id,
    ))

    filter_parts = [f"assignee={kind_filter}"] + [
        f"{name}={value}" for name, value in
        (("status", status_filter), ("priority", priority_filter), ("tag", tag_filter), ("repo", repo_filter))
        if value
    ]
    label = "Todos" if status_filter else "Open todos"
    if not todos:
        print(f"No {label.lower()} found ({', '.join(filter_parts)})")
        return 0
    print(f"{label} ({', '.join(filter_parts)}):\n")

    for todo in todos:
        print_task_line(todo, "")
        if todo.blocked_reason:
            print(f"  BLOCKED: {todo.blocked_reason}")
        print()
    return 0


def _collect_tasks(tasks: list[dict[str, Any]], filters: TaskFilters, todos: list[Todo]) -> None:
    """Append matching tasks to todos.

    Without a status filter, subtasks of closed tasks are skipped along with their parent.
    """
    for raw in tasks:
        todo = parse_todo(raw)
        in_scope = todo.status == filters.status if filters.status else todo.status in OPEN_STATUSES
        matches = (
            in_scope
            and filters.kind in ("all", todo.assignee_kind)
            and (not filters.priority or todo.priority == filters.priority)
            and (not filters.tag or filters.tag in raw.get("tags", []))
            and (not filters.repo or filters.repo in raw.get("repos", []))
        )
        if matches:
            todos.append(todo)
        if "subtasks" in raw and (filters.status or in_scope):
            _collect_tasks(raw["subtasks"], filters, todos)


def show_todo(file_path: Path, task_id: str) -> int:
    """Print one task with every field that is set, and its subtasks."""
    task, _ = require_task(load_view(file_path), task_id)
    print_task_tree(task, show_subtasks=True)
    return 0
