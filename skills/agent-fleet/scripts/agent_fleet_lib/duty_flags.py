"""Duty-wake flags read from the timed tools' result files and the tick's lead entries, never from a claim.

Spec: No-Idle Protocol, Outcome Checks (R-FLEET-050). Anything unknown or malformed counts as a flag.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .errors import FleetError
from .wakelog import Entry
from .yamlio import load_mapping, plain

HANG_PREFIXES = ("stall-likely:", "blocked:")
HANG_WARNINGS = ("watch-miss:", "hang-batched:")


def _pool_flagged(pool: object) -> bool:
    """Return whether a pace pool entry carries a flag; any flag value counts, and a malformed entry is a flag."""
    return not isinstance(pool, dict) or "flag" in pool


def _repo_flagged(repo: object) -> bool:
    """Return whether a repo entry is over its cap; a malformed entry is a flag."""
    return not isinstance(repo, dict) or ("over_cap" in repo and repo["over_cap"] is not False)


def _list_flagged(data: dict, key: str, flagged: Callable[[object], bool]) -> bool:
    """Return whether the section at key is malformed or holds a flagged item; an absent section is not a flag."""
    if key not in data:
        return False
    items = data[key]
    return not isinstance(items, list) or any(flagged(item) for item in items)


def result_flagged(path: Path) -> bool:
    """Return whether a result file reports a flag: a pace pool flag, an over-cap repo, or a malformed file.

    A file with neither a pools nor a repos section is malformed. A pool's flag field is absent when it has none,
    so any flag value, known or unknown, counts.
    """
    try:
        data = plain(load_mapping(path))
    except (FleetError, OSError):
        return True
    if "pools" not in data and "repos" not in data:
        return True
    return _list_flagged(data, "pools", _pool_flagged) or _list_flagged(data, "repos", _repo_flagged)


def leads_flagged(entries: list[Entry]) -> bool:
    """Return whether a lead entry carries a stall-likely or blocked reason, or a watch-miss or hang-batched warning."""
    for entry in entries:
        if any(reason.startswith(HANG_PREFIXES) for reason in entry.reasons):
            return True
        if any(warning.startswith(HANG_WARNINGS) for warning in entry.warnings):
            return True
    return False
