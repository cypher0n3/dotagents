"""Task constants, parsing, and lookups over the todos tree."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from . import cli_tolerance, text_search
from .errors import TodosError


# Allowed values, kept in step with assets/todos-schema.json.
STATUSES = ("pending", "in_progress", "blocked", "done", "cancelled")
OPEN_STATUSES = ("pending", "in_progress", "blocked")
PRIORITIES = ("low", "medium", "high", "critical")
FILE_OPS = ("create", "read", "update", "delete")
ASSIGNEE_KINDS = ("human", "agent")


@dataclass
class Todo:
    """A task with defaults filled in, for listing and display; raw is the task as stored."""
    id: str
    title: str
    status: str
    priority: str
    assignee_kind: str
    assignee_display: str
    created: datetime | None
    blocked_reason: str | None
    raw: dict[str, Any]


@dataclass
class TaskFilters:
    """List filters; None means no filter, and kind "all" matches every assignee."""
    kind: str
    status: str | None
    priority: str | None
    tag: str | None
    repo: str | None = None
    refs: list[Any] | None = None
    any_ref: bool = False
    search: text_search.Matcher | None = None


def parse_datetime(value: Any) -> datetime | None:
    """Return value as a UTC-aware datetime, or None if it is missing or not a recognized format."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    moment = cli_tolerance.parse_timestamp(value)
    if moment is not None:
        return moment
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_todo(raw: dict[str, Any]) -> Todo:
    """Build a Todo from a stored task; raises KeyError if the task has no title."""
    assignee = raw.get("assignee", {})
    scalar = assignee if isinstance(assignee, str) else None
    assignee = {} if scalar is not None else assignee
    kind = "agent" if scalar is not None else assignee.get("kind", "unassigned")

    if scalar is not None:
        display = scalar
    elif kind == "human":
        name = assignee.get("name", "")
        display = f"human:{name}" if name else "human"
    elif kind == "agent":
        agent_type = assignee.get("agent_type", "unknown")
        display = f"agent:{agent_type}"
    else:
        display = "unassigned"

    return Todo(
        id=raw.get("id", ""),
        title=raw["title"],
        status=raw.get("status", "pending"),
        priority=raw.get("priority", "medium"),
        assignee_kind=kind,
        assignee_display=display,
        created=parse_datetime(raw.get("created")),
        blocked_reason=raw.get("blocked_reason"),
        raw=raw,
    )


def priority_sort_key(priority: str) -> int:
    """Sort critical first; an unknown priority sorts as medium."""
    return {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(priority, 2)


MAX_ID_WORDS = 5


def cap_id_words(task_id: str) -> str:
    """Return task_id cut after its fifth word, a word being a run of letters and digits, noting any cut on stderr."""
    words = list(re.finditer(r"[A-Za-z0-9]+", task_id))
    if len(words) <= MAX_ID_WORDS:
        return task_id
    capped = task_id[: words[MAX_ID_WORDS - 1].end()]
    cli_tolerance.note_fix(sys.stderr, f"cut ID '{task_id}' to '{capped}'; an ID holds at most {MAX_ID_WORDS} words")
    return capped


def generate_id(title: str, existing_ids: set[str]) -> str:
    """Slugify title (at most MAX_ID_WORDS whole words), adding -1, -2, ... until it is not in existing_ids."""
    base = "-".join(re.findall(r"[a-z0-9]+", title.lower())[:MAX_ID_WORDS]) or "task"
    candidate = base
    counter = 1
    while candidate in existing_ids:
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def collect_all_ids(tasks: list[dict[str, Any]]) -> set[str]:
    """Return the IDs of all tasks, including subtasks."""
    ids = set()
    for task in tasks:
        if "id" in task:
            ids.add(task["id"])
        if "subtasks" in task:
            ids.update(collect_all_ids(task["subtasks"]))
    return ids


def find_task_by_id(tasks: list[dict[str, Any]], task_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Return (task, the list that holds it), searching subtasks too, or None if not found."""
    for task in tasks:
        if task.get("id") == task_id:
            return (task, tasks)
        if "subtasks" in task:
            result = find_task_by_id(task["subtasks"], task_id)
            if result:
                return result
    return None


def ancestors(tasks: list[dict[str, Any]], target: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Return the tasks above target, the root first, found by identity; [] at the top level, None if absent."""
    for task in tasks:
        if task is target:
            return []
        below = ancestors(task.get("subtasks") or [], target)
        if below is not None:
            return [task, *below]
    return None


def require_task(data: dict[str, Any], task_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return what find_task_by_id returns for task_id, or raise TodosError naming the missing task."""
    found = find_task_by_id(data["todos"], task_id)
    if found is None:
        raise TodosError(f"Task '{task_id}' not found")
    return found


def prune_dependencies(tasks: list[dict[str, Any]], removed_ids: set[str]) -> list[tuple[str, list[str]]]:
    """Drop removed_ids from every depends_on list at any depth, deleting lists left empty.

    Return (task ID, the IDs dropped from it) for each task that changed.
    """
    pruned = []
    for task in tasks:
        if "depends_on" in task:
            dropped = sorted(set(task["depends_on"]) & removed_ids)
            if dropped:
                pruned.append((task.get("id", "unknown"), dropped))
                task["depends_on"] = [dep for dep in task["depends_on"] if dep not in removed_ids]
                if not task["depends_on"]:
                    del task["depends_on"]
        if "subtasks" in task:
            pruned.extend(prune_dependencies(task["subtasks"], removed_ids))
    return pruned


def drop_missing_dependencies(tasks: list[dict[str, Any]]) -> list[tuple[str, list[str]]]:
    """Prune every dependency that names no task, at any depth; return what prune_dependencies returns."""
    all_ids = collect_all_ids(tasks)
    missing: set[str] = set()

    def collect(level: list[dict[str, Any]]) -> None:
        for task in level:
            listed = task.get("depends_on")
            if isinstance(listed, list):
                missing.update(dep for dep in listed if isinstance(dep, str) and dep not in all_ids)
            collect(task.get("subtasks") or [])

    collect(tasks)
    return prune_dependencies(tasks, missing) if missing else []


def check_dependency_graph(tasks: list[dict[str, Any]], allow_missing: bool = False) -> None:
    """Raise ValueError if the dependencies form a loop, or, unless allow_missing, a dependency names no task."""
    graph: dict[str, list[str]] = {}
    _collect_dependencies(tasks, None if allow_missing else collect_all_ids(tasks), graph)
    done: set[str] = set()
    for task_id in graph:
        _check_loop(task_id, graph, [], done)


def _collect_dependencies(tasks: list[dict[str, Any]], all_ids: set[str] | None,
                          graph: dict[str, list[str]]) -> None:
    """Map each task ID to its dependencies, top-down; with all_ids, raise ValueError for one that names no task."""
    for task in tasks:
        listed = task.get("depends_on")
        deps = [dep for dep in listed if isinstance(dep, str)] if isinstance(listed, list) else []
        for dep in deps:
            if all_ids is not None and dep not in all_ids:
                raise ValueError(f"Dependency '{dep}' of task '{task.get('id', '?')}' not found")
        if "id" in task:
            graph[task["id"]] = deps
        _collect_dependencies(task.get("subtasks") or [], all_ids, graph)


def _check_loop(task_id: str, graph: dict[str, list[str]], path: list[str], done: set[str]) -> None:
    """Depth-first walk from task_id; raise ValueError naming the loop when the walk meets its own path."""
    if task_id in done:
        return
    if task_id in path:
        if path[-1] == task_id:
            raise ValueError(f"Task '{task_id}' cannot depend on itself")
        loop = path[path.index(task_id):] + [task_id]
        raise ValueError(f"Dependency loop: {' -> '.join(loop)}")
    for dep in graph.get(task_id, []):
        _check_loop(dep, graph, path + [task_id], done)
    done.add(task_id)
