"""The daemon's decision log, wake_log.yaml: one entry per captain per tick, rotated at log.max_entries."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .errors import FleetError
from .policy import fleet_terms
from .lockfile import locked
from .tools import FLEET_MONITOR
from .yamlio import atomic_write, dump_file, load_yaml, plain

LOG_FILE = "wake_log.yaml"
ROTATED_FILE = "wake_log.1.yaml"


@dataclass
class Entry:
    """One decision: wake, skip, or error, with the keys the spec lists."""

    time: str
    decision: str
    captain: str = ""
    reasons: list[str] = field(default_factory=list)
    skip_reason: str = ""
    send: dict = field(default_factory=dict)
    wake_file: str = ""
    wake_id: str = ""
    delivery_form: str = ""
    warnings: list[str] = field(default_factory=list)
    alarm: str = ""
    # herdr's focused flag for the captain's pane, logged for information only (spec: Deferral and Inert Wakes).
    focused: bool | None = None

    def as_dict(self) -> dict:
        """Return the entry with empty optional keys left out."""
        full = {"time": self.time, "decision": self.decision, "captain": self.captain, "reasons": self.reasons,
                "skip_reason": self.skip_reason, "send": self.send, "wake_file": self.wake_file,
                "wake_id": self.wake_id, "delivery_form": self.delivery_form,
                "warnings": self.warnings, "alarm": self.alarm, "focused": self.focused}
        return {key: value for key, value in full.items()
                if value or key in ("time", "decision") or (key == "focused" and value is not None)}


class WakeLog:
    """Append-only YAML list of entries, newest last; the daemon is its one writer."""

    def __init__(self, directory: Path, max_entries: int) -> None:
        self.path = directory / LOG_FILE
        self.max_entries = max_entries

    def entries(self) -> list[dict]:
        """Return the current file's entries."""
        if not self.path.is_file():
            return []
        data = plain(load_yaml(self.path))
        if data is None:
            return []
        if not isinstance(data, list):
            raise FleetError(f"{self.path} must hold a YAML list")
        return [fleet_terms.fields(entry) if isinstance(entry, dict) else entry for entry in data]

    def append(self, entry: Entry) -> None:
        """Append one entry, first rotating the file to wake_log.1.yaml when it is full.

        A file that does not parse is moved aside with a timestamped name and a new log starts with an error entry
        naming it, so a damaged log never stops the daemon.
        """
        with locked(self.path):
            try:
                entries = self.entries()
            except FleetError as error:
                entries = [self._set_aside(entry.time, error).as_dict()]
            if len(entries) >= self.max_entries:
                self.path.replace(self.path.with_name(ROTATED_FILE))
                entries = []
            atomic_write(self.path, dump_file([*entries, entry.as_dict()], FLEET_MONITOR))

    def _set_aside(self, time: str, error: FleetError) -> Entry:
        """Move the unreadable log aside and return the error entry that starts the new one."""
        stamp = "".join(char for char in time if char.isalnum())
        aside = self.path.with_name(f"wake_log.bad-{stamp}.yaml")
        self.path.replace(aside)
        return Entry(time=time, decision="error", skip_reason=f"unreadable wake log moved to {aside.name}: {error}")
