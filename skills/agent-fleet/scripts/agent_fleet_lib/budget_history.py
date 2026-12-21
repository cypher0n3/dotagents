"""Shared meter history consumers (Fleet Budget: Writing Records and Event Log Rotation)."""

from __future__ import annotations

import os
from datetime import date, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import budget_lines, budget_records, budget_window, meter, noidle_log
from .errors import FleetError


def readings(entries: list[str], pool: str) -> list[tuple[int, meter.Reading]]:
    """Return readable pool readings with their original log positions, in reading-time order."""
    found = []
    for index, line in enumerate(entries):
        text = meter.event_text(noidle_log.strip_carried(line))
        if not text.startswith(f"METER {pool} "):
            continue
        reading = meter.parse_meter_text(text)
        if reading is not None and reading.ok:
            found.append((index, reading))
    return sorted(found, key=lambda item: item[1].read_at)


def window_indices(entries: list[str], pool: dict, now: datetime) -> set[int]:
    """Keep stable windows, the nonpending reading and the first usable local-day baseline."""
    history = []
    latest = {}
    for index, reading in readings(entries, pool["name"]):
        window = budget_window.resolve(history, reading, pool.get("window_hours"))
        if window.state == "started":
            latest["nonpending"] = index
            if window.drift == "none":
                latest["good"] = index
        if reading.read_at.astimezone().date() == now.astimezone().date():
            latest.setdefault("day", index)
        history.append(reading)
    return set(latest.values())


def local_zone() -> tzinfo:
    """Read the process's local zone, retaining its daylight-saving transitions."""
    zone = (os.environ.get("TZ") or "").removeprefix(":")
    try:
        if zone and not Path(zone).is_absolute():
            return ZoneInfo(zone)
        path = Path(zone) if zone else Path("/etc/localtime")
        with path.open("rb") as source:
            return ZoneInfo.from_file(source)
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        raise FleetError(f"cannot read local timezone {zone or '/etc/localtime'}: {error}") from error


def computed_day(records: list[dict], policy: dict, pool: dict, now: datetime,
                 entries: list[str], *, fleet: str | None) -> float:
    """Return today's effective day line, refusing missing history rather than inventing a baseline."""
    zone = local_zone()
    today = now.astimezone(zone).date()
    history = [reading for _, reading in readings(entries, pool["name"]) if reading.read_at <= now]
    remedy = "this quartermaster call requires --source with the operator's words"
    if not history:
        raise FleetError(f"{remedy}: no readable METER reading")
    current = history[-1]
    window = budget_window.resolve(history[:-1], current, pool.get("window_hours"))
    if window.resets_at <= now:
        raise FleetError(f"{remedy}: the last readable window has ended")
    baseline = next((reading for reading in history if reading.read_at.astimezone(zone).date() == today
                     and reading.read_at >= window.start), None)
    if baseline is None and window.start.astimezone(zone).date() != today:
        raise FleetError(f"{remedy}: no readable METER baseline for today")
    target, due = budget_records.effective_target(records, pool["name"], now, fleet=fleet)
    rules = budget_lines.Rules(target, budget_records.due_value(due),
                               budget_records.day_target(records, pool["name"], today.isoformat(), now, fleet=fleet))
    settings = policy.get("budget") or {}
    calendar = budget_lines.Calendar(zone, settings.get("quiet_hours") or {},
                                     frozenset(date.fromisoformat(day) for day in settings.get("quiet_days", [])))
    return budget_lines.day_line(window, baseline or 0.0, rules, now, calendar).day_target
