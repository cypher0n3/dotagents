"""Loading, validating, and atomically writing the todos file."""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import file_repair, fleet_config, locked_file, schema_lite, yaml_lite
from .errors import TodosError, WriteError
from .models import check_dependency_graph

SCHEMA_PATH = Path(__file__).resolve().parent.parent.parent / "assets" / "todos-schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
TOOL = fleet_config.BOARD_TOOL


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML file, keeping its comments and layout for the next write."""
    data = yaml_lite.load(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold a YAML mapping")
    return data


def dump_yaml(data: dict[str, Any], path: Path) -> None:
    """Write data to path as YAML through the checked writer in the schema's key order, keeping any loaded comments."""
    file_repair.schema_order(data, SCHEMA)
    yaml_lite.dump_checked(data, path, TOOL)


@contextlib.contextmanager
def lock(path: Path) -> Iterator[None]:
    """Hold the todos file's lock; a lock that cannot be taken is a TodosError."""
    # Enter the lock outside the with body, so an OSError the caller raises is not reported as a lock failure.
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(locked_file.locked(path))
        except OSError as e:
            raise TodosError(f"cannot lock {path}: {e}") from e
        yield


def validate_schema(data: dict[str, Any]) -> None:
    """Raise ValueError if data does not match the todos schema."""
    try:
        schema_lite.validate(data, SCHEMA)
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
            if ("historical" in task) != ("recorded_at" in task):
                raise ValueError(f"Task '{task.get('id', '?')}' must have both historical and recorded_at, or neither")
            if "subtasks" in task:
                check_tasks(task["subtasks"], f"{task.get('id', '?')}.subtasks")

    check_tasks(data["todos"], "todos")
    check_dependency_graph(data["todos"], allow_missing)


def check_data(data: dict[str, Any]) -> None:
    """Run the schema and structure checks of a write; raise TodosError when they fail."""
    try:
        validate_schema(data)
        validate_todos_structure(data)
    except ValueError as e:
        raise TodosError(f"Validation failed: {e}; changes not written to preserve file integrity") from e


def write_data(data: dict[str, Any], file_path: Path) -> None:
    """Validate data, then write it atomically; raise TodosError or WriteError when either fails.

    yaml_lite.dump_checked writes a synced temporary file beside the target, parses it back, keeps
    the last good copy in the state directory, and renames it over the target, so a failed write never
    leaves a partial file (R-FLEET-066).
    """
    check_data(data)
    try:
        dump_yaml(data, file_path)
    except (OSError, yaml_lite.YamlLiteError) as e:
        raise WriteError(str(e)) from e


def commit(data: dict[str, Any], file_path: Path, dry_run: bool, preview: str) -> bool:
    """Check data; under dry_run print preview, the command's `Dry run:` line, and return False, else write data
    and return True."""
    if dry_run:
        check_data(data)
        print(preview)
        return False
    write_data(data, file_path)
    return True


def get_default_path() -> Path:
    """Return $TODOS_FILE, the fleet board, or todos.yaml outside a fleet."""
    if os.environ.get("TODOS_FILE"):
        return Path(os.environ["TODOS_FILE"])
    try:
        config = fleet_config.load(os.environ, Path.cwd())
    except fleet_config.FleetConfigError as error:
        raise TodosError(str(error)) from error
    if config.work_root is not None:
        return config.data_dir() / "todos.yaml"
    return Path("todos.yaml")
