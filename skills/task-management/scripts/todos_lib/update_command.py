"""The update command, which done and start also use."""

from __future__ import annotations

import argparse
import contextlib
from dataclasses import replace
import sys
from pathlib import Path

from . import file_repair
from .claims import update_claim
from .io_ops import check_data, write_data
from .loading import load_and_validate_file
from .models import find_task_by_id
from .mutations import apply_field_updates, touch_meta
from .repair import KIND


def update_todo(file_path: Path, task_id: str, args: argparse.Namespace, dry_run: bool = False) -> int:
    """Apply the field flags in args to a task and write the file."""
    data = load_and_validate_file(file_path)
    if isinstance(data, int):
        return data

    task_result = find_task_by_id(data["todos"], task_id)
    if not task_result:
        print(f"Error: Task '{task_id}' not found", file=sys.stderr)
        return 1

    task, _ = task_result

    try:
        task_id, updates = apply_field_updates(task, data, task_id, args)
        updates.extend(update_claim(task, args, file_path))
        file_repair.load_repaired(file_path, replace(KIND, lock=contextlib.nullcontext), "todos", sys.stderr, dry_run)
    except (ValueError, file_repair.RepairError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if not updates:
        print("No updates specified")
        return 0

    touch_meta(data)

    if dry_run:
        if check_data(data):
            return 1
        print(f"Dry run: would update task '{task_id}': {', '.join(updates)}")
        return 0

    result_code = write_data(data, file_path)
    if not result_code:
        print(f"Updated task '{task_id}': {', '.join(updates)}")
    return result_code
