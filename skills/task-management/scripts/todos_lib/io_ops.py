"""Loading, validating, and atomically writing the todos file."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import schema_lite, yaml_lite

SCHEMA_PATH = Path(__file__).resolve().parent.parent.parent / "assets" / "todos-schema.json"


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML file, keeping its comments and layout for the next write."""
    data = yaml_lite.load(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold a YAML mapping")
    return data


def dump_yaml(data: dict[str, Any], path: Path) -> None:
    """Write data to path as YAML through the checked writer, keeping any loaded comments."""
    yaml_lite.dump_checked(data, path)


def validate_schema(data: dict[str, Any], schema_path: Path) -> None:
    """Raise ValueError if data does not match the JSON Schema at schema_path."""
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    try:
        schema_lite.validate(data, schema)
    except schema_lite.SchemaValidationError as e:
        raise ValueError(f"Schema validation failed: {e}") from e


def validate_todos_structure(data: dict[str, Any]) -> None:
    """Raise ValueError if the todos list is missing or two tasks share an ID."""
    if "todos" not in data:
        raise ValueError("Missing 'todos' array in YAML structure")
    ids_seen = set()

    def check_task(task: dict[str, Any]) -> None:
        if "id" in task:
            task_id = task["id"]
            if task_id in ids_seen:
                raise ValueError(f"Duplicate todo ID: {task_id}")
            ids_seen.add(task_id)
        if "subtasks" in task:
            for subtask in task["subtasks"]:
                check_task(subtask)

    for todo in data["todos"]:
        check_task(todo)


def load_and_validate_file(file_path: Path) -> dict[str, Any] | int:
    """Load and check the file; return its data, or print the error and return exit code 1."""
    try:
        data = load_yaml(file_path)
        validate_todos_structure(data)
        return data
    except FileNotFoundError:
        print(f"Error: File not found: {file_path}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f"Error loading YAML: {e}", file=sys.stderr)
        return 1


def write_data(data: dict[str, Any], file_path: Path, validate_after: bool = True) -> int:
    """Validate data, then write it atomically; return 0, or print the error and return 1.

    yaml_lite.dump_checked writes a synced temporary file beside the target, parses it back, keeps
    the previous board as <name>.good, and renames it over the target, so a failed write never
    leaves a partial file (R-FLEET-066).
    """
    if validate_after:
        try:
            validate_schema(data, SCHEMA_PATH)
            validate_todos_structure(data)
        except ValueError as e:
            print(f"Error: Validation failed: {e}", file=sys.stderr)
            print("Changes not written to preserve file integrity.", file=sys.stderr)
            return 1

    try:
        yaml_lite.dump_checked(data, file_path)
    except (OSError, yaml_lite.YamlLiteError) as e:
        print(f"Error writing file: {e}", file=sys.stderr)
        return 1
    _report_repairs(data, file_path)
    return 0


def _report_repairs(data: dict[str, Any], file_path: Path) -> None:
    """Say on stderr when this write turned hand-written inline lists into block style."""
    repairs = getattr(data, "yaml_repairs", [])
    if repairs:
        print(f"repaired {len(repairs)} inline list(s) in {file_path}", file=sys.stderr)


def get_default_path() -> Path:
    """Return $TODOS_FILE, or todos.yaml in the current directory."""
    return Path(os.environ.get("TODOS_FILE", "todos.yaml"))
