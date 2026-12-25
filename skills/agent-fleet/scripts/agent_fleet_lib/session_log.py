"""Sessions the fleet event log holds for an agent (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import re

from . import eventlog
from .paths import state_dir

PENDING = "from the exit line"
_BLANK_SESSIONS = frozenset({PENDING, "unknown", "pending"})
_RECORDED = re.compile(r"agents (?:launch|relaunch|stop) (\S+) pane=(\S+)(?: session=(.*?))?(?: pending)?$")
_START_RECORD = re.compile(r"agents (?:launch|relaunch) (\S+) pane=(\S+) session=(.*)$")


def held(io, fleet: str, name: str) -> str:
    """Return the last session field. A blank field, and a missing log, are unknown."""
    path = state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG
    if not path.is_file():
        return "unknown"
    found = None
    folded = name.casefold()
    for text in eventlog.entries(path.read_text(encoding="utf-8")):
        match = _RECORDED.search(text)
        if match and match.group(1).casefold() == folded and match.group(3) is not None:
            found = match.group(3).strip()
    if not found or found in _BLANK_SESSIONS:
        return "unknown"
    return found


def started(io, fleet: str, name: str, pane: str) -> str | None:
    """Return the id this tool resumed, empty for a fresh start, or None when this pane has no start."""
    path = state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG
    if not path.is_file():
        return None
    found = None
    folded = name.casefold()
    for text in eventlog.entries(path.read_text(encoding="utf-8")):
        match = _START_RECORD.search(text)
        if match and match.group(1).casefold() == folded and match.group(2) == pane:
            found = match.group(3).strip()
    if found is None:
        return None
    if not found or found in _BLANK_SESSIONS:
        return ""
    return found


def stored(text: str | None) -> str:
    """Return a session id. Display text, pending, and unknown are not ids."""
    session = (text or "").strip()
    if session in _BLANK_SESSIONS:
        return ""
    return session


def last(io, fleet: str, name: str) -> tuple[str, str] | None:
    """Return the pane and session id of the last record, or None when the log has none."""
    path = state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG
    if not path.is_file():
        return None
    found = None
    for text in eventlog.entries(path.read_text(encoding="utf-8")):
        match = _RECORDED.search(text)
        if match and match.group(1).casefold() == name.casefold():
            found = (match.group(2), stored(match.group(3)))
    return found
