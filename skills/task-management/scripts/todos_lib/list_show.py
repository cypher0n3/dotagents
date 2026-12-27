"""The list and show commands."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import cli_tolerance, ref_config, refs, text_search
from .display import print_task_tree, task_line
from .errors import TodosError
from .loading import load_view
from .models import OPEN_STATUSES, TaskFilters, Todo, ancestors, parse_todo, priority_sort_key, require_task


def list_todos(
    file_path: Path, kind_filter: str, *, status_filter: str | None = None,
    priority_filter: str | None = None, tag_filter: str | None = None, repo_filter: str | None = None,
    ref_filter: list[refs.Spec] | None = None, any_ref: bool = False, search: text_search.Matcher | None = None,
    show_all: bool = False,
) -> int:
    """List tasks matching the filters; only open tasks unless a status is given."""
    data = load_view(file_path)
    if ref_filter:
        settings = ref_config.load(data)
        try:
            ref_filter = [refs.resolve_spec(spec, settings, sys.stderr) for spec in ref_filter]
        except ValueError as error:
            raise TodosError(str(error)) from error
    filters = TaskFilters(kind=kind_filter, status=status_filter, priority=priority_filter, tag=tag_filter,
                          repo=repo_filter, refs=ref_filter, any_ref=any_ref, search=search)
    todos: list[Todo] = []
    _collect_tasks(data["todos"], filters, todos, [])
    todos.sort(key=lambda t: (
        priority_sort_key(t.priority),
        t.created if t.created else datetime.max.replace(tzinfo=timezone.utc),
        t.id,
    ))

    filter_parts = [f"assignee={kind_filter}"] + [
        f"{name}={value}" for name, value in
        (("status", status_filter), ("priority", priority_filter), ("tag", tag_filter), ("repo", repo_filter))
        if value
    ] + [f"ref={spec.text()}" for spec in ref_filter or []] + (["any"] if any_ref and ref_filter else []) + (
        [f"search={' | '.join(search.options.patterns)}"] if search else [])
    label = "Todos" if status_filter else "Open todos"
    if not todos:
        line = cli_tolerance.output.summary("no tasks match")
        text = f"No {label.lower()} found ({', '.join(filter_parts)})\n{line}\n"
    else:
        blocks = [task_line(todo, "") + (f"\n  BLOCKED: {todo.blocked_reason}" if todo.blocked_reason else "")
                  for todo in todos]
        shown = "\n\n".join(cli_tolerance.output.cap(blocks, show_all, str(file_path)))
        line = cli_tolerance.output.summary(f"{len(todos)} tasks listed")
        text = f"{label} ({', '.join(filter_parts)}):\n\n{shown}\n\n{line}\n"
    cli_tolerance.output.emit(text, sys.stdout, sys.stderr, "todos.py", os.environ)
    return 0


def _collect_tasks(tasks: list[dict[str, Any]], filters: TaskFilters, todos: list[Todo],
                   inherited: list[tuple[dict, str]]) -> None:
    """Append matching tasks to todos, each seeing the refs it inherits.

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
            and _ref_filters_hold(raw, filters, inherited)
        )
        if matches:
            todos.append(todo)
        if "subtasks" in raw and (filters.status or in_scope):
            _collect_tasks(raw["subtasks"], filters, todos, refs.passed_down(raw, inherited))


def _ref_filters_hold(raw: dict[str, Any], filters: TaskFilters, inherited: list[tuple[dict, str]]) -> bool:
    """Return whether the --ref and --search filters hold for a task with its effective refs."""
    if not filters.refs and not filters.search:
        return True
    held = [ref for ref, _ in refs.effective(raw, inherited)]
    if filters.refs:
        hits = [any(refs.matches(spec, ref) for ref in held) for spec in filters.refs]
        if not (any(hits) if filters.any_ref else all(hits)):
            return False
    if filters.search:
        texts = [str(raw.get("title", "")), str(raw.get("description", "")), *(str(ref["id"]) for ref in held)]
        return filters.search.accepts("\n".join(texts))
    return True


def show_todo(file_path: Path, task_id: str) -> int:
    """Print one task with every field that is set, and its subtasks."""
    data = load_view(file_path)
    task, _ = require_task(data, task_id)
    inherited = refs.inherited_from(ancestors(data["todos"], task) or [])
    settings = ref_config.load(data) if inherited or _has_refs([task]) else None
    print_task_tree(task, show_subtasks=True, refs_shown=(inherited, settings))
    return 0


def _has_refs(tasks: list[dict[str, Any]]) -> bool:
    """Return whether any task at any depth holds refs."""
    return any(task.get("refs") or _has_refs(task.get("subtasks") or []) for task in tasks)
