"""Reading and atomically writing the YAML and JSON files the fleet tools own."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from . import locked_file, yaml_lite
from .errors import FleetError


def load_yaml(path: Path) -> object:
    """Parse the YAML file at path, raising FleetError with the path on any failure."""
    try:
        return yaml_lite.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise FleetError(f"cannot read {path}: {error.strerror}") from error
    except yaml_lite.YamlLiteError as error:
        raise FleetError(f"invalid YAML in {path}: {error}") from error


def load_mapping(path: Path, *, reader: Callable[[Path], object] = load_yaml) -> dict:
    """Parse the YAML file at path and require a mapping; an empty file is an empty mapping."""
    data = reader(path)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise FleetError(f"{path} must hold a YAML mapping")
    return data


def load_json(path: Path) -> dict:
    """Parse the JSON object at path."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise FleetError(f"cannot read {path}: {error.strerror}") from error
    except json.JSONDecodeError as error:
        raise FleetError(f"invalid JSON in {path}: {error}") from error
    if not isinstance(data, dict):
        raise FleetError(f"{path} must hold a JSON object")
    return data


def atomic_write(path: Path, text: str) -> None:
    """Replace path with text in one synced rename through the shared locked_file helper."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        locked_file.write_text_atomic(path, text)
    except OSError as error:
        raise FleetError(f"cannot write {path}: {error.strerror or error}") from error


def write_checked(path: Path, data: object, tool: yaml_lite.Tool) -> None:
    """Write data as YAML through the checked writer: temporary file, parse back, keep the last good copy, rename.

    The board and state.yaml are written only this way (spec: Board and State Writes, R-FLEET-066); the caller
    holds the file's lock.
    The file starts with the do-not-edit comment naming tool.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        yaml_lite.dump_checked(data, path, tool)
    except OSError as error:
        raise FleetError(f"cannot write {path}: {error.strerror or error}") from error
    except yaml_lite.YamlLiteError as error:
        raise FleetError(f"cannot write {path}: {error}") from error


def dump_yaml(data: object) -> str:
    """Return data as YAML text from the in-repository library, for output that is not a file."""
    return yaml_lite.dumps(data)


def dump_file(data: object, tool: yaml_lite.Tool) -> str:
    """Return data as the text of a YAML file a tool writes: dump_yaml with the tool's do-not-edit comment first."""
    return yaml_lite.dumps_stamped(data, tool)


def plain(data: object) -> object:
    """Return a copy of loaded YAML as plain dicts and lists, for JSON Schema validation and comparison."""
    if isinstance(data, dict):
        return {str(key): plain(value) for key, value in data.items()}
    if isinstance(data, list):
        return [plain(item) for item in data]
    return data


def plain_mapping(data: dict) -> dict:
    """Return a loaded mapping as a plain dict."""
    return {str(key): plain(value) for key, value in data.items()}
