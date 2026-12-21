"""No-idle ladder lines in the fleet event log: their forms, the miss count, and the quartermaster's own outcome line.

The event log is the ladder's only record (spec: No-Idle Protocol, Escalation Ladder; R-FLEET-019).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

QUARTERMASTER_KINDS = ("acted", "escalated", "none-needed")
_STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) (.*)$")
_MISS = re.compile(r"^MISS (\d+) (\S+) ")
_CHECKED = re.compile(r"^CHECKED (\S+) ")
_CARRIED = re.compile(r"^(.*) carried-from \S+$")
_OUTCOME = re.compile(r"^OUTCOME (\S+) duty=(\S+) kind=(\S+)$")


def review_wake(name: str, reason: str, wake_file: str) -> str:
    """Return the line written when a review, duty, or violation wake is delivered."""
    return f"REVIEW-WAKE {name} {reason} {wake_file}"


def review_retry(name: str, wake_id: str) -> str:
    """Return the line written in place of REVIEW-WAKE when a retried wake id lands (spec: Wake Identity)."""
    return f"REVIEW-RETRY {name} {wake_id}"


def checked(name: str, reason: str, outcome: str) -> str:
    """Return the line written when a check finds a visible outcome; it resets the ladder."""
    return f"CHECKED {name} {reason}: {outcome}"


def miss(count: int, name: str, reason: str, rung: str) -> str:
    """Return the line written, before the rung acts, when a check misses."""
    return f"MISS {count} {name} {reason}: {rung}"


def parse_time(text: str) -> float | None:
    """Return the POSIX time of a UTC timestamp written to the second, or None when it is not one."""
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def strip_carried(line: str) -> str:
    """Return a line without its carried-from suffix, so a carried line reads like its original."""
    found = _CARRIED.match(line)
    return found.group(1) if found else line


def _split(line: str) -> tuple[float | None, str]:
    match = _STAMP.match(strip_carried(line))
    return (parse_time(match.group(1)), match.group(2)) if match else (None, line)


def carry(lines: list[str], backup: str, extra: set[int] | None = None) -> list[str]:
    """Return each ladder's newest MISS or CHECKED line, in log order, marked carried-from the backup.

    A line carried before keeps one suffix, the newest backup's (R-FLEET-051).
    """
    newest: dict[tuple[str, str], int] = {}
    for index, line in enumerate(lines):
        name = _ladder_name(_split(line)[1])
        if name:
            newest[(name, _scope(_ladder_reason(_split(line)[1])))] = index
    chosen = sorted(set(newest.values()) | (extra or set()))
    return [f"{strip_carried(lines[index])} carried-from {backup}" for index in chosen]


def miss_count(lines: list[str], name: str, reason: str | None = None) -> int:
    """Return the name's current miss count from the newest MISS or CHECKED line for it.

    A MISS resumes from its recorded count and a CHECKED means the ladder was reset, so a rotation that dropped
    older lines never restarts the count lower than the last recorded rung; REVIEW-WAKE lines are ignored.
    """
    for line in reversed(lines):
        text = _split(line)[1]
        if reason is not None and _scope(_ladder_reason(text)) != _scope(reason):
            continue
        found = _MISS.match(text)
        if found and found.group(2).casefold() == name.casefold():
            return int(found.group(1))
        found = _CHECKED.match(text)
        if found and found.group(1).casefold() == name.casefold():
            return 0
    return 0


def decided_since(lines: list[str], name: str, since: float, reason: str | None = None) -> bool:
    """Return whether a MISS or CHECKED line for name was written at or after since, deciding that window."""
    for line in lines:
        written, text = _split(line)
        if reason is not None and _scope(_ladder_reason(text)) != _scope(reason):
            continue
        if _ladder_name(text).casefold() == name.casefold() and written is not None and written >= int(since):
            return True
    return False


def _scope(reason: str) -> str:
    """Group all captain review reasons while keeping each armada duty role independent."""
    return reason if reason in ("duty", "admiral-duty") else "captain"


def _ladder_reason(text: str) -> str:
    """Return the reason that distinguishes concurrent operational checks for one actor."""
    parts = text.split()
    index = 3 if text.startswith("MISS ") else 2
    return parts[index].removesuffix(":") if len(parts) > index else ""


def _ladder_name(text: str) -> str:
    """Return the name a MISS or CHECKED line is for, or an empty string for any other line."""
    found = _MISS.match(text)
    if found:
        return found.group(2)
    found = _CHECKED.match(text)
    return found.group(1) if found else ""


def quartermaster_outcome(lines: list[str], name: str, wake_ids: list[str], since: float, flagged: bool) -> bool:
    """Return whether the quartermaster wrote its own OUTCOME line for one of these wakes at or after since.

    none-needed counts only for a wake that carried no flag needing action.
    """
    for line in lines:
        written, text = _split(line)
        found = _OUTCOME.match(text)
        if not found or written is None or written < int(since):
            continue
        who, wake_id, kind = found.groups()
        if who.casefold() == name.casefold() and wake_id in wake_ids and kind in QUARTERMASTER_KINDS:
            if kind != "none-needed" or not flagged:
                return True
    return False
