"""The log's one writer and baseline carry (Fleet Budget: Event Log Rotation)."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import admiral_role, noidle_log, yaml_lite
from .errors import FleetError
from .heartbeat import ISO_FORMAT
from .lockfile import locked, prune_backups
from .policy_defaults import default
from .tools import EVENT_LOG as EVENT_LOG_TOOL
from .yamlio import atomic_write

EVENT_LOG = "event_log.yaml"


@dataclass(frozen=True)
class Limits:
    """Rotation limits from policy: quartermaster.event_log.max_entries and backups.keep."""

    max_entries: int = field(default_factory=lambda: int(default("quartermaster.event_log.max_entries")))
    keep: int = field(default_factory=lambda: int(default("backups.keep")))


def limits(policy: dict | None) -> Limits:
    """Return the rotation limits from a validated policy, or the schema defaults without one.

    With no quartermaster or admiral there is no event_log section, so max_entries is the schema default.
    """
    if policy is None:
        return Limits()
    event_log = admiral_role.infrastructure(policy).get("event_log")
    return Limits(keep=int(policy["backups"]["keep"]),
                  **({"max_entries": int(event_log["max_entries"])} if event_log else {}))


def stamp(now: float) -> str:
    """Return a UTC ISO 8601 timestamp to the second."""
    return datetime.fromtimestamp(now, timezone.utc).strftime(ISO_FORMAT)


def entries(text: str) -> list[str]:
    """Parse the log text; the log must be a YAML list of strings."""
    try:
        data = yaml_lite.loads(text) if text.strip() else []
        data = [] if data is None else data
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


def _rotate(path: Path, current: list[str], now: float, keep: int, line: str) -> None:
    """Prepare the carry, copy a backup, atomically replace the log with the carry and new event, then prune.

    The backup is named by its second and a sequence, so same-second rotations sort and never clash.
    """
    second = f"{path.name}.bak-{datetime.fromtimestamp(now, timezone.utc):%Y%m%dT%H%M%S}"
    taken = [old.name.removeprefix(f"{second}-").removesuffix("-rotate")
             for old in path.parent.glob(f"{second}-*-rotate")]
    sequence = max((int(number) for number in taken if number.isdigit()), default=-1) + 1
    backup = path.with_name(f"{second}-{sequence:06d}-rotate")
    # Policy loading also uses this log writer; defer its rotation-only consumer until the write.
    budget_carry = importlib.import_module(f"{__package__}.budget_carry")
    extra = budget_carry.indices(current, path, datetime.fromtimestamp(now, timezone.utc), sys.stderr)
    carried = yaml_lite.stamp("".join(quoted_line(item) for item in noidle_log.carry(current, backup.name, extra)),
                              EVENT_LOG_TOOL)
    original = path.read_text(encoding="utf-8")
    atomic_write(backup, original)
    try:
        atomic_write(path, carried + line)
    except (OSError, FleetError):
        backup.unlink()
        raise
    prune_backups(path, keep)


def append(path: Path, text: str, now: float, bounds: Limits) -> str:
    """Append one event stamped with now (read before the lock is taken); return the line written."""
    return decide_append(path, lambda _lines: text, now, bounds)


def backups(path: Path) -> list[Path]:
    """Return the kept rotation backups of the log, oldest first."""
    return sorted(path.parent.glob(f"{path.name}.bak-*-rotate"))


def read_retained(path: Path) -> list[str]:
    """Snapshot every retained event oldest first under the writer's lock, so rotation cannot hide an outcome."""
    with locked(path):
        paths = [*backups(path), *([path] if path.is_file() else [])]
        return [line for source in paths for line in _read(source)]


def read_since(path: Path, since: float) -> list[str]:
    """Return the log's lines, after its newest rotated backup's when the log was started after since, so a window
    reaching back to since sees the lines a rotation moved out (Desktop Notifications, Levels)."""
    lines = _read(path) if path.is_file() else []
    kept = backups(path)
    if kept and _rotated_at(path, kept[-1]) > since:
        return [*_read(kept[-1]), *lines]
    return lines


def _rotated_at(path: Path, backup: Path) -> float:
    """Return when a backup was rotated out, from its name: <log>.bak-<YYYYmmddTHHMMSS>-<sequence>-rotate."""
    second = backup.name.removeprefix(f"{path.name}.bak-")[:15]
    return datetime.strptime(second, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc).timestamp()


def _read(path: Path) -> list[str]:
    """Return the lines of one event log file, with a read failure as FleetError."""
    try:
        return entries(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise FleetError(f"cannot read {path}: {error.strerror}") from error


def decide_append(path: Path, decide: Callable[[list[str]], str | None], now: float, bounds: Limits,
                  history: bool = False) -> str:
    """Read the backups and the log, let decide return the event or None, and append it, all under one lock.

    decide sees the log's lines, after every kept backup's when history is set, oldest first, so a
    read-decide-write cannot race another writer.
    Return the line written, or an empty string when decide returned None.
    """
    with locked(path):
        before = path.read_text(encoding="utf-8") if path.is_file() else ""
        current = entries(before)
        older = [line for old in backups(path) for line in _read(old)] if history else []
        text = decide(older + current)
        if text is None:
            return ""
        quoted_line(text)
        line = quoted_line(f"{stamp(now)} {text}")
        if len(current) >= bounds.max_entries:
            _rotate(path, current, now, bounds.keep, line)
        else:
            head = yaml_lite.stamp(before, EVENT_LOG_TOOL)
            atomic_write(path, head + ("" if head.endswith("\n") else "\n") + line)
        try:
            entries(path.read_text(encoding="utf-8"))
        except FleetError as error:
            atomic_write(path, before)
            raise FleetError(f"event log append failed validation and was undone: {error}") from error
    return line.strip()
