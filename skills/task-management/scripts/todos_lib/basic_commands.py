"""The init, add, and remove commands."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from . import cli_tolerance, yaml_lite
from .errors import TodosError
from .io_ops import commit, lock, write_data
from .loading import editing
from .models import (ancestors, cap_id_words, collect_all_ids, find_task_by_id, generate_id, prune_dependencies,
                     require_task)
from .mutations import apply_field_updates, now_iso, touch_meta


def init_file(file_path: Path, title: str | None) -> int:
    """Create an empty todos file; refuse to overwrite an existing one."""
    with lock(file_path):
        if file_path.exists():
            raise TodosError(f"{file_path} already exists")
        meta: dict[str, Any] = {"title": title} if title else {}
        meta["created"] = meta["updated"] = now_iso()
        write_data({"meta": meta, "todos": []}, file_path)
    print(f"Created {file_path}")
    return 0


def add_todo(file_path: Path, args: argparse.Namespace, dry_run: bool = False) -> int:
    """Add a task at the root or under --parent; its fields go through the same code as update."""
    with editing(file_path, dry_run) as data:
        at = getattr(args, "at", None)
        if not args.id:
            existing = _open_task_with_title(data, args.parent, args.title, at)
            if existing is not None:
                cli_tolerance.note_fix(sys.stderr, "returned the existing task, which already holds this request")
                print(yaml_lite.dumps({"id": existing, "created": False}), end="")
                return 0
        existing_ids = collect_all_ids(data["todos"])
        task_id = cap_id_words(args.id) if args.id else generate_id(args.title, existing_ids)
        if task_id in existing_ids:
            _return_repeat(data, task_id, args)
            return 0

        new_task: dict[str, Any] = {"id": task_id, "title": args.title, "created": at or now_iso()}
        if at:
            new_task.update(historical=True, recorded_at=now_iso())
        try:
            apply_field_updates(new_task, data, task_id, args)
        except ValueError as e:
            raise TodosError(str(e)) from e

        if getattr(args, "parent", None):
            parent_result = find_task_by_id(data["todos"], args.parent)
            if not parent_result:
                raise TodosError(f"Parent task '{args.parent}' not found")
            parent_result[0].setdefault("subtasks", []).append(new_task)
            location = f"as subtask of {args.parent}"
        else:
            data["todos"].append(new_task)
            location = "at root level"

        touch_meta(data)
        if commit(data, file_path, dry_run, f"Dry run: would add task '{task_id}' {location}"):
            print(yaml_lite.dumps({"id": task_id, "created": True}), end="")
    return 0


def _return_repeat(data: dict[str, Any], task_id: str, args: argparse.Namespace) -> None:
    """Print the task that --id names as not created when it has the title and parent asked for; else raise."""
    task, _ = require_task(data, task_id)
    chain = ancestors(data["todos"], task) or []
    parent = chain[-1]["id"] if chain else None
    title = str(task.get("title", ""))
    if title.strip() != args.title.strip():
        raise TodosError(f"Task ID '{task_id}' already exists with the title '{title}'; use another --id, "
                         "or update that task")
    wanted = getattr(args, "parent", None) or None
    if parent != wanted:
        where = f"under '{parent}'" if parent else "at the top level"
        asked = f"under '{wanted}'" if wanted else "at the top level"
        raise TodosError(f"Task ID '{task_id}' already exists {where}, not {asked}; use another --id, "
                         "or move that task")
    cli_tolerance.note_fix(sys.stderr, "returned the existing task, which already holds this request")
    print(yaml_lite.dumps({"id": task_id, "created": False}), end="")


def _open_task_with_title(data: dict[str, Any], parent: str | None, title: str, at: str | None) -> str | None:
    """Return the ID of a task at parent, or at the root, titled title once trimmed and neither done nor cancelled.

    With at, only a historical task created at that time matches.
    """
    siblings = data["todos"]
    if parent:
        found = find_task_by_id(data["todos"], parent)
        siblings = found[0].get("subtasks", []) if found else []
    return next((task["id"] for task in siblings if str(task.get("title", "")).strip() == title.strip()
                 and task.get("status") not in ("done", "cancelled")
                 and (at is None or ("historical" in task and task.get("created") == at))), None)


def remove_todo(file_path: Path, task_id: str, recursive: bool = False, dry_run: bool = False) -> int:
    """Remove a task, and with recursive its subtasks, then drop dependencies on every removed task."""
    with editing(file_path, dry_run) as data:
        task, parent_list = require_task(data, task_id)
        subtask_count = len(task.get("subtasks", []))
        if subtask_count and not recursive:
            raise TodosError(f"Task '{task_id}' has subtasks. Use --recursive.")
        subtask_note = f" and {subtask_count} subtask(s)" if subtask_count else ""

        parent_list.remove(task)
        prune_dependencies(data["todos"], collect_all_ids([task]))
        touch_meta(data)
        if commit(data, file_path, dry_run, f"Dry run: would remove task '{task_id}'{subtask_note}"):
            print(f"Removed task '{task_id}'{subtask_note}")
    return 0
