"""Keyed operator alert files (spec: Escalation Ladder, quartermaster ladder; Daemon Liveness, Outside Watchdog)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from . import fleet_config
from .yamlio import atomic_write

CLOSED = ".closed"


def alert_stamp(now: float) -> str:
    """Return the colon-free UTC episode start stamp, such as 20261212T100000Z."""
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def file_prefix(key: str) -> str:
    """Return the file-name form of a key: each ':' replaced by '_'."""
    return key.replace(":", "_")


def write_alert(inbox: Path, key: str, now: float, text: str, env: Mapping[str, str] | None = None) -> Path:
    """Write `Key: <key>` then text to <key with _>_<stamp>.md in inbox and return its path."""
    inbox = fleet_config.prepare_inbox(inbox, env)
    path = inbox / f"{file_prefix(key)}_{alert_stamp(now)}.md"
    atomic_write(path, f"Key: {key}\n{text}")
    return path


def open_alert(inbox: Path, key: str) -> Path | None:
    """Return the open alert file for key, one named for it and not ending in .closed, or None."""
    if not inbox.is_dir():
        return None
    prefix = f"{file_prefix(key)}_"
    found = sorted(path for path in inbox.iterdir() if path.name.startswith(prefix) and not path.name.endswith(CLOSED))
    return found[0] if found else None


def read_alert(path: Path) -> str:
    """Return an alert file's text, with undecodable bytes replaced, so a damaged file never stops a run."""
    return path.read_bytes().decode("utf-8", errors="replace")


def is_well_formed(text: str, key: str) -> bool:
    """Return whether the alert text starts with its `Key: <key>` line."""
    return text.startswith(f"Key: {key}\n")


def close_alert(path: Path, now: float) -> Path:
    """Append `RECOVERED <stamp>` as bytes, never decoding the file, and rename it to end in .closed."""
    with path.open("ab") as handle:
        handle.write(f"RECOVERED {alert_stamp(now)}\n".encode("utf-8"))
    closed = path.with_name(path.name + CLOSED)
    path.rename(closed)
    return closed
