"""The todos file's kind for the shared file repair (spec: docs/specs/file-repair.md, Files in Scope)."""

from __future__ import annotations

import json
import re
from typing import Any

from . import file_repair, locked_file
from .io_ops import SCHEMA_PATH, dump_yaml, validate_todos_structure

# The forms todos.py itself writes: ...Z, and ISO 8601 with +00:00 and an optional fraction.
_WRITTEN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|(\.\d+)?\+00:00)")


def _check(data: Any) -> str | None:
    try:
        # A dependency on a missing task is dropped on load, not refused (spec: task-management.md, Dependencies).
        validate_todos_structure(data, allow_missing=True)
    except ValueError as error:
        return str(error)
    return None


# The first task ID a check message names: the start of a loop, or a quoted ID.
_NAMED_ID = re.compile(r"loop: (\S+)|'([^']+)'")


def _locate(text: str, message: str) -> int | None:
    """Return the line of the `id:` entry of the task the check message names, or None."""
    named = _NAMED_ID.search(message)
    if named is None:
        return None
    task_id = named.group(1) or named.group(2)
    for number, line in enumerate(text.split("\n"), start=1):
        if line.strip().lstrip("- ") == f"id: {task_id}":
            return number
    return None


KIND = file_repair.Kind(lock=locked_file.locked, write=dump_yaml,
                        schema=json.loads(SCHEMA_PATH.read_text(encoding="utf-8")), check=_check, locate=_locate,
                        timestamp_keys=frozenset({"created", "updated", "completed"}),
                        timestamp_written=lambda value: bool(_WRITTEN.fullmatch(value)))
