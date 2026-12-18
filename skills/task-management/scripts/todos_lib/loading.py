"""Loading the todos file for a command: the repaired data, checked the way a write checks it."""

from __future__ import annotations

import contextlib
import io
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, TextIO

from . import file_repair
from .errors import LoadError, TodosError
from .io_ops import check_data, lock, validate_todos_structure
from .models import drop_missing_dependencies
from .repair import KIND


def load_view(file_path: Path) -> dict[str, Any]:
    """Return the read-only view: repaired in memory with its notes discarded, checked, and read without the lock."""
    return _prepare(_read(file_path, io.StringIO(), dry_run=True), file_path)


@contextlib.contextmanager
def editing(file_path: Path, dry_run: bool = False, repair: bool = True) -> Iterator[dict[str, Any]]:
    """Hold the file's lock while a command edits it and yield the checked data.

    With repair, drift is written first unless dry_run; without it, the data is repaired in memory only and the
    command persists the repair itself once its own change is known to be valid.
    """
    with lock(file_path):
        stream = sys.stderr if repair else io.StringIO()
        yield _prepare(_read(file_path, stream, dry_run or not repair), file_path)


def _read(file_path: Path, stream: TextIO, dry_run: bool) -> Any:
    """Return the file's data with drift repaired; a missing or unreadable file is a TodosError."""
    try:
        return file_repair.load_held(file_path, KIND, "todos", stream, dry_run)
    except FileNotFoundError as e:
        raise TodosError(f"File not found: {file_path}") from e
    except OSError as e:
        raise LoadError(str(e)) from e


def _prepare(data: Any, file_path: Path) -> dict[str, Any]:
    """Check the structure, drop missing dependencies and null tags, then run the checks a write runs."""
    try:
        if not isinstance(data, dict):
            raise ValueError(f"{file_path} must hold a YAML mapping")
        validate_todos_structure(data, allow_missing=True)
        _note_dropped(drop_missing_dependencies(data["todos"]))
        _drop_null_tags(data["todos"])
    except ValueError as e:
        raise TodosError(str(e)) from e
    except (TypeError, AttributeError) as e:
        # todos is not a list of mappings.
        raise LoadError(str(e)) from e
    check_data(data)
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
