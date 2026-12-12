"""The coordinator event log's one writer: append one quoted line, validate, restore on failure, rotate."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import yaml_lite
from .errors import FleetError
from .lockfile import locked, prune_backups
from .yamlio import atomic_write

EVENT_LOG = "event_log.yaml"
DEFAULT_MAX_ENTRIES = 2000


@dataclass(frozen=True)
class Limits:
    """Rotation limits from policy: coordinator.event_log.max_entries and backups.keep."""

    max_entries: int = DEFAULT_MAX_ENTRIES
    keep: int = 10


def limits(policy: dict | None) -> Limits:
    """Return the rotation limits from a policy, or the defaults."""
    policy = policy or {}
    coordinator = policy.get("coordinator") or {}
    return Limits(max_entries=int((coordinator.get("event_log") or {}).get("max_entries", DEFAULT_MAX_ENTRIES)),
                  keep=int((policy.get("backups") or {}).get("keep", 10)))


def stamp(now: float) -> str:
    """Return a UTC ISO 8601 timestamp to the second."""
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def entries(text: str) -> list[str]:
    """Parse the log text; the log must be a YAML list of strings."""
    try:
        data = yaml_lite.loads(text) if text.strip() else []
    except yaml_lite.YamlLiteError as error:
        raise FleetError(f"the event log is not valid YAML: {error}") from error
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        raise FleetError("the event log must be a YAML list of quoted lines")
    return list(data)


def quoted_line(text: str) -> str:
    """Return one YAML list item holding text as a double-quoted scalar; control and line-break characters fail."""
    if not text.isprintable() or not text.strip():
        raise FleetError("an event must be one non-empty line of printable characters")
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'- "{escaped}"\n'


def _rotate(path: Path, now: float, keep: int) -> None:
    rotated = path.with_name(f"{path.name}.bak-{datetime.fromtimestamp(now, timezone.utc):%Y%m%dT%H%M%S}-rotate")
    path.replace(rotated)
    prune_backups(path, keep)


def append(path: Path, text: str, now: float, bounds: Limits) -> str:
    """Append one event stamped with now (read before the lock is taken); return the line written."""
    quoted_line(text)
    line = quoted_line(f"{stamp(now)} {text}")
    with locked(path):
        before = path.read_text(encoding="utf-8") if path.is_file() else ""
        if len(entries(before)) >= bounds.max_entries:
            _rotate(path, now, bounds.keep)
            before = ""
        atomic_write(path, before + ("" if before.endswith("\n") or not before else "\n") + line)
        try:
            entries(path.read_text(encoding="utf-8"))
        except FleetError as error:
            atomic_write(path, before)
            raise FleetError(f"event log append failed validation and was undone: {error}") from error
    return line.strip()
