"""The move, clean, and meta commands."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .errors import TodosError
from .io_ops import commit, write_data
from .loading import editing, load_view
from .models import collect_all_ids, find_task_by_id, prune_dependencies, require_task
from .mutations import set_or_clear, touch_meta


def move_todo(
    file_path: Path, task_id: str, parent_id: str | None, to_root: bool = False, dry_run: bool = False
) -> int:
    """Move a task under parent_id, or to the root with to_root."""
    with editing(file_path, dry_run) as data:
        task, old_parent_list = require_task(data, task_id)
        if to_root:
            if old_parent_list is data["todos"]:
                print(f"Task '{task_id}' is already at root level")
                return 0
            new_list = data["todos"]
            location, preview = "root level", "root level"
        else:
            parent_result = find_task_by_id(data["todos"], parent_id)  # type: ignore
            if not parent_result:
                raise TodosError(f"Parent task '{parent_id}' not found")
            parent_task, _ = parent_result
            if parent_id in collect_all_ids([task]):
                raise TodosError(f"Cannot move task '{task_id}' under itself or its subtask '{parent_id}'")
            if task in parent_task.get("subtasks", []):
                print(f"Task '{task_id}' is already a subtask of '{parent_id}'")
                return 0
            new_list = parent_task.setdefault("subtasks", [])
            location, preview = f"subtask of {parent_id}", f"be subtask of '{parent_id}'"

        old_parent_list.remove(task)
        new_list.append(task)
        _cleanup_empty_subtasks(data["todos"])
        touch_meta(data)
        if commit(data, file_path, dry_run, f"Dry run: would move task '{task_id}' to {preview}"):
            print(f"Moved task '{task_id}' to {location}")
    return 0


def _cleanup_empty_subtasks(tasks: list[dict[str, Any]]) -> None:
    """Delete subtasks lists left empty by a move, at any depth."""
    for t in tasks:
        if "subtasks" in t and not t["subtasks"]:
            del t["subtasks"]
        elif "subtasks" in t:
            _cleanup_empty_subtasks(t["subtasks"])


def clean_todos(file_path: Path, dry_run: bool) -> int:
    """Remove done tasks, keeping a done task that still has open subtasks, and drop dependencies on them."""
    with editing(file_path, dry_run) as data:
        removed: list[dict[str, Any]] = []
        cleaned_tasks = [cleaned for task in data["todos"] if (cleaned := _process_task_for_clean(task, removed))]
        if not removed:
            print("No completed todos to remove.")
            return 0

        done_ids = {task["id"] for task in removed if "id" in task}
        print(f"Found {len(removed)} completed todo(s) to remove:")
        for todo_id in sorted(done_ids):
            print(f"  - {todo_id}")
        for task in removed:
            if "id" not in task:
                print(f"  - (no id) {task.get('title', '')}")

        pruned_deps = prune_dependencies(cleaned_tasks, done_ids)
        if pruned_deps:
            print(f"\nPruning {len(pruned_deps)} dependency reference(s):")
            for todo_id, removed_ids in pruned_deps:
                print(f"  {todo_id}: removed {', '.join(removed_ids)}")

        data["todos"] = cleaned_tasks
        touch_meta(data)
        if commit(data, file_path, dry_run, f"\nDry run: would remove {len(removed)} todo(s) (no changes written)"):
            print(f"\nRemoved {len(removed)} completed todo(s), {len(cleaned_tasks)} remaining.")
    return 0


def _process_task_for_clean(task: dict[str, Any], removed: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return task without its done subtasks, or None if it is done and nothing open remains under it.

    Appends every removed task to removed, whether or not it has an ID.
    """
    status = task.get("status", "pending")

    cleaned_subtasks = []
    if "subtasks" in task:
        for subtask in task["subtasks"]:
            cleaned = _process_task_for_clean(subtask, removed)
            if cleaned:
                cleaned_subtasks.append(cleaned)

    if status == "done":
        if cleaned_subtasks:
            task_copy = task.copy()
            task_copy["subtasks"] = cleaned_subtasks
            return task_copy
        removed.append(task)
        return None

    if cleaned_subtasks:
        task["subtasks"] = cleaned_subtasks
    elif "subtasks" in task:
        del task["subtasks"]
    return task


def meta_command(file_path: Path, args: argparse.Namespace) -> int:
    """Print the meta section with --show, or set or clear its title and created timestamp."""
    title, created = getattr(args, "title", None), getattr(args, "created", None)
    if getattr(args, "show", False) or (title is None and created is None):
        _print_meta(load_view(file_path), getattr(args, "show", False))
        return 0
    with editing(file_path) as data:
        meta = data.get("meta", {})
        updates = [change for field, value in (("title", title), ("created", created))
                   if (change := set_or_clear(meta, field, value))]
        if not updates:
            print("No action specified. Use --show, --title, or --created")
            return 0
        data["meta"] = meta
        touch_meta(data)
        write_data(data, file_path)
    print(f"Updated meta: {', '.join(updates)}")
    return 0


def _print_meta(data: dict[str, Any], show: bool) -> None:
    """Print the meta section for --show, or the hint that no action was given."""
    if not show:
        print("No action specified. Use --show, --title, or --created")
    elif "meta" in data:
        print("Meta:")
        for key, value in data["meta"].items():
            print(f"  {key}: {value}")
    else:
        print("No meta section")
