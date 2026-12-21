"""The standalone captain and a captain's trusted relays and routine work.

Spec: docs/specs/fleet-roles.md, Standalone Captain and Trusted Relays and Routine Work (R-ROLE-023, R-ROLE-027,
R-ROLE-028).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .layout import FleetConfigError

ROUTINE_WORK = ("status-report", "read-only-check", "written-plan", "dotagents-sync")


def captain_name(entries: Mapping[str, Mapping]) -> str | None:
    """Return the agent with role captain, or, in a map with no role keys, the one named captain ignoring case."""
    if any("role" in entry for entry in entries.values()):
        return next((name for name, entry in entries.items() if entry.get("role") == "captain"), None)
    return next((name for name in entries if name.casefold() == "captain"), None)


def standalone_captain(entries: Mapping[str, Mapping]) -> str | None:
    """Return the captain's name when the agents map holds the captain and no other agent, else None."""
    captain = captain_name(entries)
    return captain if captain is not None and len(entries) == 1 else None


def relays(path: Path, value: object) -> list[str]:
    """Return the relays list; two identities that differ only in case are an error. The schema checks each one."""
    found = list(value or [])
    folded: dict[str, str] = {}
    for identity in found:
        previous = folded.setdefault(str(identity).casefold(), str(identity))
        if previous != identity:
            raise FleetConfigError(f"{path}: relays lists {previous} and {identity}, which differ only in case")
    return found


def routine_work(value: object) -> tuple[str, ...]:
    """Return the routine work list, the default when unset; the schema checks each item."""
    return ROUTINE_WORK if value is None else tuple(value)
