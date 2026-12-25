"""Hang and idle watch by agent name, with rename carry-over and the pane-ID fallback (spec: Fleet Monitor Daemon)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .errors import FleetError
from .herdr import Seat
from .names import is_safe_name
from .screen import stall_hash
from .watchlist import entry_key


@dataclass(frozen=True)
class Tracked:
    """One watched agent this tick; fallback means herdr lost detection and only the pane is left."""

    key: str
    pane: str
    kind: str
    state: str
    fallback: bool = False


def seat_key(seat: Seat) -> str:
    """Return the state key of a seat: its name, or pane:<id> for an unnamed pane."""
    return seat.name or f"pane:{seat.pane}"


def label(key: str, pane: str) -> str:
    """Return the agent label for the typed WAKE line: a safe name, otherwise the pane ID."""
    return key if is_safe_name(key.lower()) else pane


def track(saved: dict[str, dict], seats: list[Seat], panes: Callable[[], set[str]],
          elsewhere: set[str], at_shell: Callable[[str], bool]) -> tuple[dict, list[Tracked]]:
    """Return the carried-over agent state and the agents watched this tick.

    A saved agent whose name vanished but whose pane holds a new name moves to that name; one whose pane still
    exists without an agent is kept by pane ID; one whose pane herdr lists as an agent outside these seats
    (elsewhere), such as one moved to another workspace, whose pane holds only its shell (at_shell), as after
    agent stop, or whose name and pane are both gone, is dropped.
    """
    by_pane = {seat.pane: seat for seat in seats}
    current = {seat_key(seat): seat for seat in seats}
    names = {}
    for key in current:
        previous = names.setdefault(entry_key(key), key)
        if previous != key:
            raise FleetError(f"agent names differ only in case: {previous} and {key}")
    carried: dict[str, dict] = {}
    fallback: list[Tracked] = []
    live_panes: set[str] | None = None
    for key, record in saved.items():
        pane = str(record.get("pane", ""))
        matched = names.get(entry_key(key))
        if matched is not None:
            carried[matched] = record
        elif pane in by_pane:
            carried.setdefault(seat_key(by_pane[pane]), record)
        else:
            live_panes = panes() if live_panes is None else live_panes
            if pane in live_panes and pane not in elsewhere and not at_shell(pane):
                carried[key] = record
                fallback.append(Tracked(key, pane, str(record.get("kind", "")), "unknown", fallback=True))
    watched = [Tracked(seat_key(seat), seat.pane, seat.kind, seat.state) for seat in seats]
    for item in watched:
        carried[item.key] = {**carried.get(item.key, {}), "pane": item.pane, "kind": item.kind}
    return carried, watched + fallback


def stall_check(record: dict, tail: list[str], patterns: list[str], now: float, seconds: int) -> bool:
    """Update the record's tail hash and return whether it has been unchanged for at least seconds."""
    digest = stall_hash(tail, patterns)
    if record.get("hash") != digest:
        record.update(hash=digest, since=now)
        return False
    return now - float(record.get("since", now)) >= seconds
