"""Day files: where they live, loading, validating, locking, and atomic writes.

Spec: docs/specs/work-log.md, Storage, Entry Schema, and Reading Across Zones.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from . import file_repair, locked_file, schema_lite, yaml_lite
from .errors import WorkLogError
from .zones import Codes

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "assets" / "work-log-schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DAY_FILE = re.compile(r"(\d{4}-\d{2}-\d{2})\.yaml")
_MONTH = re.compile(r"\d{4}-\d{2}-[a-z0-9]+")


def folder_name(date: str, code: str) -> str:
    """Return the month folder name YYYY-MM-<code> for a date."""
    return f"{date[:7]}-{code}"


def day_path(root: Path, date: str, code: str) -> Path:
    """Return the day file of date in the month folder of code."""
    return root / folder_name(date, code) / f"{date}.yaml"


def code_of(path: Path) -> str:
    """Return the zone code a day file's month folder ends with."""
    return path.parent.name[len("YYYY-MM-"):]


def files_on(root: Path, date: str) -> list[Path]:
    """Return every day file of date, in any month folder of that month, sorted by folder name."""
    return sorted(path for path in root.glob(f"{date[:7]}-*/{date}.yaml") if path.is_file())


def files_between(root: Path, first: str, last: str) -> list[Path]:
    """Return every day file dated first to last, inclusive, listing the month folders once."""
    try:
        folders = [folder for folder in root.iterdir() if _MONTH.fullmatch(folder.name)
                   and first[:7] <= folder.name[:7] <= last[:7] and folder.is_dir()]
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as error:
        raise WorkLogError(f"Cannot read {root}: {error}") from error
    found = []
    for folder in folders:
        try:
            found.extend(path for path in folder.iterdir()
                         if _DAY_FILE.fullmatch(path.name) and first <= path.stem <= last and path.is_file())
        except OSError as error:
            raise WorkLogError(f"Cannot read {folder}: {error}") from error
    return sorted(found, key=lambda path: (path.name, path.parent.name))


def all_day_files(root: Path) -> list[Path]:
    """Return every day file under root, newest date first."""
    found = [path for path in root.glob("????-??-*/*.yaml") if _DAY_FILE.fullmatch(path.name) and path.is_file()]
    return sorted(found, key=lambda path: (path.name, path.parent.name), reverse=True)


def instant(text: str) -> datetime:
    """Return the moment a written timestamp names."""
    return datetime.fromisoformat(text)


def load(path: Path, codes: Codes) -> dict[str, Any]:
    """Load and validate a day file; raise WorkLogError when it is missing or invalid."""
    try:
        data = yaml_lite.load(path)
    except FileNotFoundError as error:
        raise WorkLogError(f"File not found: {path}") from error
    except yaml_lite.YamlLiteError as error:
        raise WorkLogError(f"Cannot parse {path}: {error}") from error
    validate(data, path, codes)
    return data


def problem(data: Any, path: Path, codes: Codes) -> str | None:
    """Return why data is not a valid day file at path, or None when it is."""
    try:
        validate(data, path, codes)
    except WorkLogError as error:
        return str(error)
    return None


def validate(data: Any, path: Path, codes: Codes) -> None:
    """Raise WorkLogError unless data matches the schema and the rules it cannot express."""
    try:
        schema_lite.validate(data, SCHEMA)
    except schema_lite.SchemaValidationError as error:
        raise WorkLogError(f"{path}: schema validation failed: {error}") from error
    meta = data["meta"]
    if meta["id"] != path.stem:
        raise WorkLogError(f"{path}: meta.id {meta['id']} does not match the file name")
    expected = folder_name(meta["id"], codes.code(meta["timezone"]))
    if path.parent.name != expected:
        raise WorkLogError(f"{path}: the month folder must be {expected} for meta.timezone {meta['timezone']}")
    seen: set[int] = set()
    for entry in data["entries"]:
        number = entry["id"]
        if number in seen:
            raise WorkLogError(f"{path}: duplicate entry id {number}")
        if number > meta["last_entry"]:
            raise WorkLogError(f"{path}: entry {number} exceeds meta.last_entry")
        seen.add(number)
        _check_order(entry, path)


def _check_order(entry: dict[str, Any], path: Path) -> None:
    times = [entry["created"], *(item["at"] for item in entry.get("appends", []))]
    moments = [instant(text) for text in times]
    if any(later < earlier for earlier, later in zip(moments, moments[1:])):
        raise WorkLogError(f"{path}: entry {entry['id']} has an append earlier than the time before it")


def new_day(date: str, zone: str, created: str) -> dict[str, Any]:
    """Return an empty day file's data."""
    return {"meta": {"id": date, "timezone": zone, "created": created, "last_entry": 0}, "entries": []}


@contextlib.contextmanager
def locked(path: Path) -> Iterator[Path]:
    """Hold the day file's exclusive lock from before a read until after the write; yield the resolved path."""
    with contextlib.ExitStack() as stack:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            real = stack.enter_context(locked_file.locked(path))
        except OSError as error:
            raise WorkLogError(f"Cannot lock {path}: {error}") from error
        yield real


def write(data: dict[str, Any], path: Path, codes: Codes) -> None:
    """Validate data, then replace path with it in one synced rename; raise WorkLogError on failure."""
    validate(data, path, codes)
    file_repair.schema_order(data, SCHEMA)
    try:
        locked_file.write_text_atomic(path, yaml_lite.dumps(data))
    except OSError as error:
        raise WorkLogError(f"Cannot write {path}: {error}") from error


def repair_kind(path: Path, codes: Codes) -> Any:
    """Return the file repair kind of the day file at path (spec: docs/specs/file-repair.md)."""

    def raise_last_entry(data: Any, _text: str) -> list[str]:
        meta = data.get("meta") if isinstance(data, dict) else None
        entries = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(meta, dict) or not isinstance(entries, list):
            return []
        highest = max((entry["id"] for entry in entries if isinstance(entry, dict)
                       and isinstance(entry.get("id"), int)), default=0)
        if isinstance(meta.get("last_entry"), int) and meta["last_entry"] >= highest:
            return []
        meta["last_entry"] = highest
        return [f"set meta.last_entry to {highest}, the highest entry id"]

    return file_repair.Kind(lock=locked, write=lambda data, target: write(data, target, codes), schema=SCHEMA,
                            check=lambda data: problem(data, path, codes), normalise=raise_last_entry)
