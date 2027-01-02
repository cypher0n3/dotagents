"""The kinds of the fleet files fleet-monitor-policy and event-log repair (spec: docs/specs/file-repair.md).

Only these tools repair; the daemon and every other reader only read, and refuse an invalid file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import eventlog, file_repair, yaml_lite
from .lockfile import locked
from .policy import fleet_terms, policy_errors, policy_schema
from .watchlist import watch_errors
from .tools import EVENT_LOG, FLEET_MONITOR_POLICY
from .yamlio import atomic_write, dump_file, plain

_DOUBLE_QUOTED_ITEM = re.compile(r'- "')


def _policy_check(data: Any) -> str | None:
    """Return why the repaired policy is still invalid, or None."""
    errors = policy_errors(data) if isinstance(data, dict) else ["the policy must be a mapping"]
    return "; ".join(errors) or None


def _policy_aliases(data: Any, _text: str) -> list[str]:
    """Accept permanent input aliases before the repair reader validates its schema."""
    if isinstance(data, dict):
        fleet_terms.policy(data)
    return []


def _watch_check(data: Any) -> str | None:
    """Return why the repaired hang watch list is still invalid, or None."""
    return "; ".join(watch_errors(plain(data))) or None


def _watch_extra(data: Any, _text: str) -> list[str]:
    """Collapse an agent named twice under one captain into one entry."""
    repairs = []
    for captain, names in (data.items() if isinstance(data, dict) else ()):
        if isinstance(names, list) and len(set(map(str, names))) != len(names):
            names[:] = list(dict.fromkeys(names))
            repairs.append(f"collapsed a repeated agent under captain {captain}")
    return repairs


def _event_check(data: Any) -> str | None:
    """Return why the repaired event log is still invalid, or None."""
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        return "the event log must be a YAML list of quoted lines"
    return None


def _event_extra(data: Any, text: str) -> list[str]:
    """Report each item written plain or single-quoted; _write_events writes every event double-quoted."""
    if not isinstance(data, list):
        return []
    return [f"re-quoted the item at line {number} with double quotes"
            for number, line in enumerate(text.split("\n"), start=1)
            if line.startswith("- ") and not _DOUBLE_QUOTED_ITEM.match(line)]


def _write_events(data: Any, path: Any) -> None:
    """Write the event log back as one double-quoted line per event."""
    atomic_write(path, yaml_lite.stamp("".join(eventlog.quoted_line(item) for item in data), EVENT_LOG))


def _write_policy_file(data: Any, path: Path) -> None:
    atomic_write(path, dump_file(data, FLEET_MONITOR_POLICY))


POLICY = file_repair.Kind(lock=locked, write=_write_policy_file,
                          schema=policy_schema(), check=_policy_check, normalise=_policy_aliases)
WATCH = file_repair.Kind(lock=locked, write=_write_policy_file,
                         check=_watch_check, normalise=_watch_extra)
EVENTS = file_repair.Kind(lock=locked, write=_write_events, check=_event_check, normalise=_event_extra)
