"""Pure pacing arithmetic (spec: Fleet Budget, Day Lines, Projections, and Window Mark for the Gate)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Literal

from . import meter
from .budget_window import Window
from .meter import Reading, tolerance
from .wallclock import in_quiet_hours

window_mark = meter.mark


@dataclass(frozen=True)
class Rules:
    """Effective records supplied by the records reader; relative due times are timedeltas from window start."""

    target: float = 100
    due: datetime | timedelta | None = None
    day_target: float | None = None
    cap: float | None = None


@dataclass(frozen=True)
class Calendar:
    """The caller's explicit local calendar, with no host time-zone lookup."""

    timezone: tzinfo = timezone.utc
    quiet_hours: Mapping[str, str] = field(default_factory=dict)
    quiet_days: frozenset[date] = frozenset()


@dataclass(frozen=True)
class DayLine:
    """A midnight rebase and today's line, retaining its bounds for projections."""

    start_value: float
    day_target: float
    mark: float
    target: float
    late_start: bool
    start: datetime
    end: datetime
    aim: datetime


def weight(start: datetime, end: datetime, calendar: Calendar) -> float:
    """Integrate local quiet minutes on the UTC timeline so DST hours count once each."""
    cursor = start.astimezone(timezone.utc)
    end = end.astimezone(timezone.utc)
    if not calendar.quiet_hours and not calendar.quiet_days:
        return max(0.0, (end - cursor).total_seconds() / 3600)
    seconds = 0.0
    while cursor < end:
        following = min(end, cursor.replace(second=0, microsecond=0) + timedelta(minutes=1))
        local = cursor.astimezone(calendar.timezone)
        if local.date() not in calendar.quiet_days and not in_quiet_hours(calendar.quiet_hours, local.time()):
            seconds += (following - cursor).total_seconds()
        cursor = following
    return seconds / 3600


def day_line(window: Window, day_start_value: float | Reading, rules: Rules, now: datetime,
             calendar: Calendar) -> DayLine:
    """Compute one day's line; a Reading baseline also supplies the timestamp for late_start."""
    local_day = now.astimezone(calendar.timezone).date()
    midnight = datetime.combine(local_day, time(), calendar.timezone).astimezone(timezone.utc)
    next_midnight = datetime.combine(local_day + timedelta(days=1), time(), calendar.timezone)
    start = max(midnight, window.start)
    end = min(next_midnight.astimezone(timezone.utc), window.resets_at)
    due = window.start + rules.due if isinstance(rules.due, timedelta) else rules.due
    aim = min(due, window.resets_at) if due is not None else window.resets_at
    calendar = calendar if weight(start, aim, calendar) else Calendar(calendar.timezone)
    value = day_start_value.used if isinstance(day_start_value, Reading) else day_start_value
    value = 0.0 if start == window.start else value
    late = (start != window.start and isinstance(day_start_value, Reading)
            and day_start_value.read_at - start > timedelta(minutes=15))
    daily = rules.target
    if start < aim and value < rules.target:
        daily = value + (rules.target - value) * weight(start, min(end, aim), calendar) / weight(start, aim, calendar)
    if rules.day_target is not None:
        daily = rules.day_target
    mark = daily
    if start < aim and value < daily:
        duration = weight(start, min(end, aim), calendar)
        share = weight(start, min(now, end, aim), calendar) / duration if duration else 1.0
        mark = min(daily, value + (daily - value) * share)
    return DayLine(value, daily, mark, rules.target, bool(late), start, end, aim)


@dataclass(frozen=True)
class Range:
    """Inclusive lower and upper estimates, never clamped to 100."""

    low: float
    high: float


ProjectionFlag = Literal["projected_over", "projected_miss", "on_track"]


@dataclass(frozen=True)
class Projection:
    """The rate and usage estimates at day end and window end; unknown has no invented estimates."""

    status: Literal["ok", "unknown"]
    baseline_hours: float
    rate_per_hour: Range | None = None
    projected: Range | None = None
    window_projected: Range | None = None
    day_flag: ProjectionFlag | None = None
    window_flag: ProjectionFlag | None = None
    exhausts_at: datetime | None = None


def _flag(projected: Range, target: float) -> ProjectionFlag:
    if projected.low > target:
        return "projected_over"
    return "projected_miss" if projected.high < target else "on_track"


def _baseline(readings: list[Reading], current: Reading, window: Window, line: DayLine) -> tuple[float, datetime]:
    cutoff = current.read_at - timedelta(hours=3)
    candidates = sorted((item for item in readings if item.ok and item.start is not None
                         and current.start is not None
                         and abs(item.start - window.start) <= tolerance(current, window.expected_hours)
                         and item.read_at <= current.read_at), key=lambda item: item.read_at)
    before = [item for item in candidates if item.read_at <= cutoff]
    if before:
        return before[-1].used, cutoff
    today = [item for item in candidates if item.read_at >= line.start]
    first = today[0] if today else current
    return first.used, first.read_at


def projection(readings: list[Reading], current: Reading, window: Window, line: DayLine,
               step: float = 1, *, limit: float = 100) -> Projection:
    """Project from the value in force three hours ago, or state the shorter available baseline."""
    baseline, at = _baseline(readings, current, window, line)
    hours = (current.read_at - at).total_seconds() / 3600
    if not current.ok or hours < 1:
        return Projection("unknown", hours)
    rate = Range(max(0.0, (current.used - baseline - step) / hours),
                 max(0.0, (current.used - baseline + step) / hours))
    daily = _project(current, line.end, rate, step)
    whole = _project(current, window.resets_at, rate, step)
    exhausts = None
    if current.used + step >= limit:
        exhausts = current.read_at
    elif rate.high > 0:
        exhausts = current.read_at + timedelta(hours=(limit - current.used - step) / rate.high)
    if exhausts is not None and exhausts >= window.resets_at:
        exhausts = None
    return Projection("ok", hours, rate, daily, whole, _flag(daily, line.day_target),
                      _flag(whole, line.target), exhausts)


def _project(current: Reading, end: datetime, rate: Range, step: float) -> Range:
    hours = max(0.0, (end - current.read_at).total_seconds() / 3600)
    return Range(current.used + rate.low * hours, current.used + step + rate.high * hours)
