"""The update command, which done and start also use."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import file_repair
from .claims import update_claim
from .errors import TodosError
from .io_ops import commit
from .loading import editing
from .models import require_task
from .mutations import apply_field_updates, record_past_status, touch_meta
from .repair import KIND


def update_todo(file_path: Path, task_id: str, args: argparse.Namespace, dry_run: bool = False) -> int:
    """Apply the field flags in args to a task and write the file; drift is repaired only once the change is valid."""
    with editing(file_path, dry_run, repair=False) as data:
        task, _ = require_task(data, task_id)
        try:
            record_past_status(task, args)
            task_id, updates = apply_field_updates(task, data, task_id, args)
            updates.extend(update_claim(task, args, file_path))
        except ValueError as e:
            raise TodosError(str(e)) from e
        file_repair.load_held(file_path, KIND, "todos", sys.stderr, dry_run)
        if not updates:
            print("No updates specified")
            return 0
        touch_meta(data)
        changes = ", ".join(updates)
        if commit(data, file_path, dry_run, f"Dry run: would update task '{task_id}': {changes}"):
            print(f"Updated task '{task_id}': {changes}")
    return 0
