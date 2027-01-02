"""The record of a fleet rename in progress (spec: docs/specs/fleet-rename.md, Interrupted Rename)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigFatal, FleetError
from .tools import FLEET_AGENTS
from .yamlio import atomic_write, dump_file, load_mapping

RECORD = ".fleet-rename.yaml"
# The records this process has already written a note about.
_NOTED: set[tuple[Path, str, str]] = set()


@dataclass(frozen=True)
class Pending:
    """The two names of an unfinished rename."""

    old: str
    new: str

    @property
    def finish(self) -> str:
        """Return the command that finishes the rename."""
        return command(self.old, self.new)

    @property
    def undo(self) -> str:
        """Return the command that puts the old name back."""
        return command(self.new, self.old)

    def __str__(self) -> str:
        return (f"fleet {self.old} is only partly renamed to {self.new}; finish with `{self.finish}` or undo with "
                f"`{self.undo}`")


def command(old: str, new: str) -> str:
    """Return the command that renames old to new."""
    return f"fleet_agents.py fleet rename {old} {new}"


def load(fleets: Path) -> Pending | None:
    """Return the unfinished rename recorded in the fleets folder, or None."""
    path = fleets / RECORD
    if not path.is_file():
        return None
    data = load_mapping(path)
    if not all(isinstance(data.get(key), str) and data[key] for key in ("old", "new")):
        raise FleetError(f"{path} must hold old and new fleet names")
    return Pending(data["old"], data["new"])


def write(fleets: Path, old: str, new: str, started: str) -> None:
    """Record the rename before its first change."""
    atomic_write(fleets / RECORD, dump_file({"old": old, "new": new, "started": started}, FLEET_AGENTS))


def clear(fleets: Path) -> None:
    """Remove the record once the rename or its undo is complete."""
    (fleets / RECORD).unlink(missing_ok=True)


def guard(fleets: Path, fleet: str, *, refuse: bool, note: Callable[[str], object]) -> None:
    """Report an unfinished rename of fleet: refuse an operational request, note a lookup once per process."""
    pending = load(fleets)
    if pending is None or fleet not in (pending.old, pending.new):
        return
    if refuse:
        raise ConfigFatal(str(pending))
    key = (fleets, pending.old, pending.new)
    if key not in _NOTED and note(str(pending)) is not False:
        _NOTED.add(key)
