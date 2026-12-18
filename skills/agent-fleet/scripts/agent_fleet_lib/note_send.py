"""Show an agent note through the fleet notifier: pass it through its level's gate, lay out its body, record it.

Spec: Desktop Notifications, Agent Notes (R-FLEET-162 through R-FLEET-171). The fleet_notify.py note command shows
a note just written, and the daemon shows the notes held for quiet hours once they end.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import eventlog, notes, notify, wallclock
from .errors import FleetError

URGENCY = {"urgent": "critical", "fyi": "normal"}
QUIET_HELD = f"skipped: {notes.QUIET}"


@dataclass
class Fleet:
    """One fleet's notes: its name, its policy, every captain's fleet decision log, its event log, and its notifier."""

    name: str
    policy: dict
    logs: list[Path]
    event_log: Path
    notifier: notify.Notifier

    def recorded(self) -> list[notes.Recorded]:
        """Return notes oldest first with their last retained outcomes, including holds older than rate limits."""
        lines = eventlog.read_retained(self.event_log)
        outcome_of, outcome_at = notes.outcomes(lines), notes.outcome_times(lines)
        found = {note.key: note for path in self.logs for card in notes.log_cards(path)
                 if (note := notes.read_card(card, self.name, outcome_of, outcome_at)) is not None}
        return sorted(found.values(), key=lambda note: (note.at, note.key))

    def quiet(self, now: float) -> bool:
        """Return whether now falls in the policy's notify.quiet_hours."""
        return wallclock.in_quiet_hours(self.notifier.settings["quiet_hours"], self.notifier.host.local_minutes(now))


def deliver(fleet: Fleet, note: notes.Recorded, now: float) -> str:
    """Show one note when its level's gate lets it through, else record why not; return the NOTIFY outcome."""
    history = [other.past() for other in fleet.recorded() if other.key != note.key]
    gate = notes.gate(note.level, note.sender, now, quiet=fleet.quiet(now), history=history,
                      limits=notes.settings(fleet.policy))
    if not gate.show:
        outcome = f"skipped: {gate.reason}" + ("" if gate.held else ", dropped")
        try:
            fleet.notifier.event(f"NOTIFY {note.key} {outcome}")
        except FleetError:
            pass
        return outcome
    body = notes.shown_body(note.body, note.captain_line, notes.held_line(history), note.link)
    # The gate has applied the note's own quiet-hours rule, so the notifier's is not applied again.
    return fleet.notifier.notify(note.key, note.title, body, now, urgent=True, urgency=URGENCY[note.level],
                                 body_cap=notes.NOTE_BODY_CAP)


def deliver_held(fleet: Fleet, now: float) -> list[str]:
    """Outside quiet hours, show the notes held for them, oldest first; return each key with its outcome."""
    if fleet.quiet(now):
        return []
    held = [note for note in fleet.recorded() if note.outcome == QUIET_HELD]
    return [f"{note.key} {deliver(fleet, note, now)}" for note in held]
