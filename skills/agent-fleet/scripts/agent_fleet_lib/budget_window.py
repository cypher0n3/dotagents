"""Pure window resolution (spec: Fleet Budget, Window Objects)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from .meter import Reading, pending, tolerance


@dataclass(frozen=True)
class Window:
    """The window in force, with alarms about the reported window kept beside it."""

    state: Literal["pending-start", "started"]
    start: datetime
    resets_at: datetime
    read_at: datetime
    expected_hours: float | None
    drift: Literal["none", "length", "moved"] = "none"
    early_reset: bool = False
    previous: Reading | None = None

    @property
    def length_hours(self) -> float:
        """Return the length of the window in force."""
        return (self.resets_at - self.start).total_seconds() / 3600


def _check(reading: Reading) -> None:
    if not reading.ok or reading.start is None or reading.resets is None or reading.resets <= reading.start:
        raise ValueError("window resolution requires a readable, ordered window")


def _drift(current: Reading, good: Reading | None, expected: float | None) -> Literal["none", "length", "moved"]:
    delta = tolerance(current, expected)
    if expected is not None and abs(current.resets - current.start - timedelta(hours=expected)) > delta:
        return "length"
    if good and abs(current.start - good.start) <= delta < abs(current.resets - good.resets):
        return "moved"
    return "none"


def _history(readings: list[Reading], current: Reading,
             expected_hours: float | None) -> tuple[Reading | None, Reading | None]:
    """Return the previous nonpending reading and stable good window from ordered history."""
    previous = None
    good = None
    for item in readings:
        if not item.ok or item.start is None or item.resets is None:
            continue
        if item.read_at > current.read_at or item == current or pending(item):
            continue
        if _drift(item, good, expected_hours) == "none":
            if good is None or abs(item.start - good.start) > tolerance(item, expected_hours):
                good = item
        previous = item
    return previous, good


def resolve(readings: list[Reading], current: Reading, expected_hours: float | None) -> Window:
    """Replay ordered history to retain the last good window; no files or clock are consulted."""
    _check(current)
    previous, good = _history(readings, current, expected_hours)
    delta = tolerance(current, expected_hours)
    early = bool(previous and current.start - previous.start > delta and previous.resets - current.read_at > delta)
    if pending(current):
        return Window("pending-start", current.read_at, current.resets, current.read_at, expected_hours,
                      early_reset=early, previous=previous)
    drift = _drift(current, good, expected_hours)
    start, resets = current.start, current.resets
    if drift != "none":
        if good and good.resets > current.read_at:
            start, resets = good.start, good.resets
        elif expected_hours is not None:
            start = resets - timedelta(hours=expected_hours)
    elif good and abs(current.start - good.start) <= delta and abs(current.resets - good.resets) <= delta:
        start, resets = good.start, good.resets
    return Window("started", start, resets, current.read_at, expected_hours, drift, early, previous)
