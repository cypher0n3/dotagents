"""The move, clean, and meta commands."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .io_ops import check_data, write_data
from .loading import load_and_validate_file
from .models import collect_all_ids, find_task_by_id, prune_dependencies
from .mutations import set_or_clear, touch_meta


def move_todo(
    file_path: Path, task_id: str, parent_id: str | None, to_root: bool = False, dry_run: bool = False
) -> int:
    """Move a task under parent_id, or to the root with to_root."""
    data = load_and_validate_file(file_path)
    if isinstance(data, int):
        return data

    task_result = find_task_by_id(data["todos"], task_id)
    if not task_result:
        print(f"Error: Task '{task_id}' not found", file=sys.stderr)
        return 1

    task, old_parent_list = task_result

    if to_root:
        if old_parent_list is data["todos"]:
            print(f"Task '{task_id}' is already at root level")
            return 0
        new_list = data["todos"]
        location, preview = "root level", "root level"
    else:
        parent_result = find_task_by_id(data["todos"], parent_id)  # type: ignore
        if not parent_result:
            print(f"Error: Parent task '{parent_id}' not found", file=sys.stderr)
            return 1
        parent_task, _ = parent_result
        if parent_id in collect_all_ids([task]):
            print(f"Error: Cannot move task '{task_id}' under itself or its subtask '{parent_id}'", file=sys.stderr)
            return 1
        if task in parent_task.get("subtasks", []):
            print(f"Task '{task_id}' is already a subtask of '{parent_id}'")
            return 0
        new_list = parent_task.setdefault("subtasks", [])
        location, preview = f"subtask of {parent_id}", f"be subtask of '{parent_id}'"

    old_parent_list.remove(task)
    new_list.append(task)
    _cleanup_empty_subtasks(data["todos"])
    touch_meta(data)
    if dry_run:
        if check_data(data):
            return 1
        print(f"Dry run: would move task '{task_id}' to {preview}")
        return 0
    result_code = write_data(data, file_path)
    if not result_code:
        print(f"Moved task '{task_id}' to {location}")
    return result_code


def _cleanup_empty_subtasks(tasks: list[dict[str, Any]]) -> None:
    """Delete subtasks lists left empty by a move, at any depth."""
    for t in tasks:
        if "subtasks" in t and not t["subtasks"]:
            del t["subtasks"]
        elif "subtasks" in t:
            _cleanup_empty_subtasks(t["subtasks"])


def clean_todos(file_path: Path, dry_run: bool) -> int:
    """Remove done tasks, keeping a done task that still has open subtasks, and drop dependencies on them."""
    data = load_and_validate_file(file_path)
    if isinstance(data, int):
        return data

    removed: list[dict[str, Any]] = []
    cleaned_tasks: list[dict[str, Any]] = []

    for task in data["todos"]:
        cleaned = _process_task_for_clean(task, removed)
        if cleaned:
            cleaned_tasks.append(cleaned)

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

    if dry_run:
        if check_data(data):
            return 1
        print(f"\nDry run: would remove {len(removed)} todo(s) (no changes written)")
        return 0

    result_code = write_data(data, file_path)
    if not result_code:
        print(f"\nRemoved {len(removed)} completed todo(s), {len(cleaned_tasks)} remaining.")
    return result_code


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
    data = load_and_validate_file(file_path)
    if isinstance(data, int):
        return data

    if getattr(args, "show", False):
        if "meta" in data:
            print("Meta:")
            for key, value in data["meta"].items():
                print(f"  {key}: {value}")
        else:
            print("No meta section")
        return 0

    meta = data.get("meta", {})
    updates = []
    for field in ("title", "created"):
        change = set_or_clear(meta, field, getattr(args, field, None))
        if change:
            updates.append(change)

    if updates:
        data["meta"] = meta
        touch_meta(data)
        result_code = write_data(data, file_path)
        if not result_code:
            print(f"Updated meta: {', '.join(updates)}")
        return result_code

    print("No action specified. Use --show, --title, or --created")
    return 0
