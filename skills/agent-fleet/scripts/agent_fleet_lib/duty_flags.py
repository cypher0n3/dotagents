"""Duty-wake flags read from the timed tools' result files and the tick's lead entries, never from a claim.

Spec: No-Idle Protocol, Outcome Checks (R-FLEET-050). Anything unknown or malformed counts as a flag.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .errors import FleetError
from .wakelog import Entry
from .yamlio import load_mapping, plain

PACE_FLAGS = frozenset({"over_pace", "behind_pace", "reset_mismatch"})
HANG_PREFIXES = ("stall-likely:", "blocked:")


def _pool_flagged(pool: object) -> bool:
    if not isinstance(pool, dict):
        return True
    return "flag" in pool


def _repo_flagged(repo: object) -> bool:
    if not isinstance(repo, dict):
        return True
    return "over_cap" in repo and repo["over_cap"] is not False


def _list_flagged(data: dict, key: str, flagged: Callable[[object], bool]) -> bool:
    if key not in data:
        return False
    items = data[key]
    return not isinstance(items, list) or any(flagged(item) for item in items)


def result_flagged(path: Path) -> bool:
    """Return whether a result file reports a flag: a pace pool flag, an over-cap repo, or a malformed file,
    including one with neither a pools nor a repos section.

    A pool's flag field is absent when it has none, so any flag value, known or unknown, counts.
    """
    try:
        data = plain(load_mapping(path))
    except (FleetError, OSError):
        return True
    if "pools" not in data and "repos" not in data:
        return True
    return _list_flagged(data, "pools", _pool_flagged) or _list_flagged(data, "repos", _repo_flagged)


def leads_flagged(entries: list[Entry]) -> bool:
    """Return whether the tick's lead entries carry a stall-likely or blocked reason, or a watch-miss
    or hang-batched warning."""
    return any(reason.startswith(HANG_PREFIXES) for entry in entries for reason in entry.reasons) or \
        any(warning.startswith(("watch-miss:", "hang-batched:")) for entry in entries for warning in entry.warnings)
