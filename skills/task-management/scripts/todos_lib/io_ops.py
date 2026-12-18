"""Loading, validating, and atomically writing the todos file."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import file_repair, fleet_config, schema_lite, yaml_lite
from .models import check_dependency_graph

SCHEMA_PATH = Path(__file__).resolve().parent.parent.parent / "assets" / "todos-schema.json"
_SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML file, keeping its comments and layout for the next write."""
    data = yaml_lite.load(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold a YAML mapping")
    return data


def dump_yaml(data: dict[str, Any], path: Path) -> None:
    """Write data to path as YAML through the checked writer in the schema's key order, keeping any loaded comments."""
    file_repair.schema_order(data, _SCHEMA)
    yaml_lite.dump_checked(data, path)


def validate_schema(data: dict[str, Any], schema_path: Path) -> None:
    """Raise ValueError if data does not match the JSON Schema at schema_path."""
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    try:
        schema_lite.validate(data, schema)
    except schema_lite.SchemaValidationError as e:
        raise ValueError(f"Schema validation failed: {e}") from e


def validate_todos_structure(data: dict[str, Any], allow_missing: bool = False) -> None:
    """Raise ValueError if the todos list is missing, a task or task list has the wrong shape, two tasks share an ID,
    or the dependencies form a loop or, unless allow_missing, name a task that does not exist.

    A hand-edited file can hold a string where a task belongs; catching it here gives an error instead of a crash
    in a later command.
    """
    if "todos" not in data:
        raise ValueError("Missing 'todos' array in YAML structure")
    ids_seen = set()

    def check_tasks(tasks: Any, where: str) -> None:
        if not isinstance(tasks, list):
            raise ValueError(f"'{where}' must be a list of tasks")
        for task in tasks:
            if not isinstance(task, dict):
                raise ValueError(f"Every entry in '{where}' must be a task mapping, not {task!r}")
            if "id" in task:
                task_id = task["id"]
                if task_id in ids_seen:
                    raise ValueError(f"Duplicate todo ID: {task_id}")
                ids_seen.add(task_id)
            if "subtasks" in task:
                check_tasks(task["subtasks"], f"{task.get('id', '?')}.subtasks")

    check_tasks(data["todos"], "todos")
    check_dependency_graph(data["todos"], allow_missing)


def check_data(data: dict[str, Any]) -> int:
    """Run the schema and structure checks of a write; return 0, or print the error and return 1."""
    try:
        validate_schema(data, SCHEMA_PATH)
        validate_todos_structure(data)
    except ValueError as e:
        print(f"Error: Validation failed: {e}; changes not written to preserve file integrity", file=sys.stderr)
        return 1
    return 0


def write_data(data: dict[str, Any], file_path: Path, validate_after: bool = True) -> int:
    """Validate data, then write it atomically; return 0, or print the error and return 1.

    yaml_lite.dump_checked writes a synced temporary file beside the target, parses it back, keeps
    the last good copy in the state directory, and renames it over the target, so a failed write never
    leaves a partial file (R-FLEET-066).
    """
    if validate_after and check_data(data):
        return 1

    try:
        dump_yaml(data, file_path)
    except (OSError, yaml_lite.YamlLiteError) as e:
        print(f"Error writing file: {e}", file=sys.stderr)
        return 1
    return 0


def get_default_path() -> Path:
    """Return $TODOS_FILE, the fleet board, or todos.yaml outside a fleet."""
    if os.environ.get("TODOS_FILE"):
        return Path(os.environ["TODOS_FILE"])
    config = fleet_config.load(os.environ, Path.cwd())
    if config.work_root is not None:
        return config.data_dir() / "todos.yaml"
    return Path("todos.yaml")
