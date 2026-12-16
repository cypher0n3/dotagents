"""Loading the todos file for a command: the repaired data, checked the way a write checks it."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import sys
from pathlib import Path
from typing import Any

from . import file_repair
from .io_ops import check_data, validate_todos_structure
from .models import drop_missing_dependencies
from .repair import KIND

# The repair is only read here, never written, and the command already holds the lock it needs (spec: Loading).
_READ_KIND = dataclasses.replace(KIND, lock=lambda _path: contextlib.nullcontext())


def load_and_validate_file(file_path: Path) -> dict[str, Any] | int:
    """Load the file as repaired in memory and run the checks a write runs; return its data, or print the error
    and return exit code 1."""
    try:
        data = file_repair.load_repaired(file_path, _READ_KIND, "todos", io.StringIO(), dry_run=True)
        if not isinstance(data, dict):
            raise ValueError(f"{file_path} must hold a YAML mapping")
        validate_todos_structure(data, allow_missing=True)
        _note_dropped(drop_missing_dependencies(data["todos"]))
        _drop_null_tags(data["todos"])
    except FileNotFoundError:
        print(f"Error: File not found: {file_path}", file=sys.stderr)
        return 1
    except (ValueError, file_repair.RepairError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except (OSError, TypeError, AttributeError) as e:
        # OSError: the file cannot be read; TypeError and AttributeError: todos is not a list of mappings.
        print(f"Error loading YAML: {e}", file=sys.stderr)
        return 1
    if check_data(data):
        return 1
    return data


def _note_dropped(dropped: list[tuple[str, list[str]]]) -> None:
    """Report each dependency dropped because it names no task; a later write keeps the drop (spec: Dependencies)."""
    for task_id, ids in dropped:
        if len(ids) == 1:
            print(f"Note: task '{task_id}' depends on {ids[0]}, which names no task; dropped it", file=sys.stderr)
        else:
            print(f"Note: task '{task_id}' depends on {', '.join(ids)}, which name no task; dropped them",
                  file=sys.stderr)


def _drop_null_tags(tasks: list[dict[str, Any]]) -> None:
    """Delete every `tags: null`, at any depth, since null means no tags (spec: agent-fleet.md, Board Tag Handling)."""
    for task in tasks:
        if "tags" in task and task["tags"] is None:
            del task["tags"]
        _drop_null_tags(task.get("subtasks", []))
