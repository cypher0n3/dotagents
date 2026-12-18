"""The quartermaster wake instance: wake the quartermaster on its duty schedule with the timed tools' results.

Spec: Quartermaster Role, Routine Duties; the duty wake's no-idle check lives in noidle_quartermaster.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from dataclasses import replace
from pathlib import Path

from . import admiral_role, duty_flags, captain_tick, noidle_quartermaster, paths, wallclock
from .errors import FleetError
from .herdr import unique_named_seat
from .names import is_safe_name
from .reasons import Found
from .wakefile import WakeBody
from .wakelog import Entry


def state_home(env: Mapping[str, str]) -> Path:
    """Return $XDG_STATE_HOME, or ~/.local/state."""
    return paths.state_home(env, Path(env.get("HOME", "~")).expanduser())


def latest_occurrence(clock: str, now: float) -> float:
    """Return the most recent local wall-clock time clock at or before now, today or yesterday.

    The day is stepped on the wall clock, so a DST change shifts no occurrence; a time the spring change skips
    maps just past the gap, and a time the autumn change repeats is its first pass.
    """
    local = datetime.fromtimestamp(now)
    hours, minutes = (int(part) for part in clock.split(":"))
    occurrence = local.replace(hour=hours, minute=minutes, second=0, microsecond=0, fold=0)
    if occurrence > local:
        occurrence -= timedelta(days=1)
    return occurrence.timestamp()


def is_due(duty: dict, last: float, now: float) -> bool:
    """Return whether a duty is due: every_minutes since the last wake, or a fixed time passed since it.

    A fixed time missed across midnight is still due, because its latest occurrence may fall on the day before.
    """
    if "every_minutes" in duty:
        return now - last >= duty["every_minutes"] * 60
    return any(last < latest_occurrence(clock, now) <= now for clock in duty["at"])


def in_quiet_hours(now: float, quiet: dict | None) -> bool:
    """Return whether the local time is inside quiet hours, which may wrap past midnight."""
    local = datetime.fromtimestamp(now)
    return wallclock.in_quiet_hours(quiet, local.hour * 60 + local.minute)


def result_path(duty: dict, env: Mapping[str, str]) -> Path:
    """Return the duty's result file; a relative path is under $XDG_STATE_HOME."""
    path = Path(duty["result_file"])
    return path if path.is_absolute() else state_home(env) / path


def result_lines(duty: dict, env: Mapping[str, str], now: float) -> tuple[str, bool]:
    """Return a line describing the duty's result file and whether the run was missed (absent or too old)."""
    path = result_path(duty, env)
    try:
        modified = path.stat().st_mtime if path.is_file() else None
    except OSError:  # removed or replaced between the check and the stat
        modified = None
    if modified is None:
        return f"- {duty['name']}: missed (no result at {path})", True
    age = (now - modified) / 60
    if age > duty["max_age_minutes"]:
        return f"- {duty['name']}: missed (result {age:.0f} minutes old at {path})", True
    return f"- {duty['name']}: read {path} ({age:.0f} minutes old)", False


def due_duties(schedule: dict, stamps: dict, now: float) -> list[dict]:
    """Return the scheduled duties due now, given each duty's last wake time."""
    return [duty for duty in schedule.get("duties") or [] if is_due(duty, float(stamps.get(duty["name"], 0)), now)]


def wake_flagged(due: list[dict], missed: tuple[bool, ...], env: Mapping[str, str],
                 captain_entries: list[Entry]) -> bool:
    """Return whether a duty wake carries a flag: a missed result, a flag in a result file, or a hang-watch entry."""
    return any(missed) or duty_flags.captains_flagged(captain_entries) or any(
        duty_flags.result_flagged(result_path(duty, env)) for duty in due)


def run(ctx: captain_tick.Context, state: dict, env: Mapping[str, str], captain_entries: list[Entry]) -> list[Entry]:
    """Dispatch infrastructure and strategic duties with separate role state and recipients."""
    schedule = ctx.policy.get("schedule") or {}
    duties = schedule.get("duties") or []
    entries = []
    for role in ("quartermaster", "admiral"):
        assigned = [duty for duty in duties if (duty["name"] == "status-note") == (role == "admiral")]
        identity = admiral_role.infrastructure(ctx.policy) if role == "quartermaster" else \
            admiral_role.identity(ctx.policy)
        if not identity:
            if assigned:
                entries.append(Entry(time=ctx.time, decision="skip", skip_reason=f"{role}-missing"))
            continue
        policy = {**ctx.policy, "quartermaster": identity, "schedule": {**schedule, "duties": assigned}}
        entries.extend(_run_role(replace(ctx, policy=policy), state, env, captain_entries, role))
    return entries


def _run_role(ctx: captain_tick.Context, state: dict, env: Mapping[str, str],
              captain_entries: list[Entry], role: str) -> list[Entry]:
    """Wake the quartermaster for the duties due now; captain_entries are this tick's captain log entries."""
    schedule = ctx.policy.get("schedule") or {}
    record = state.setdefault(role, {})
    ctx = replace(ctx, outcome_checks=record.setdefault("outcome_checks", {}), duty_role=role,
                  pending_wakes=record.setdefault("pending_wake", {}))
    stamps = record.setdefault("duties", {})
    entries = noidle_quartermaster.decide(ctx) + noidle_quartermaster.retry_violation(ctx, record)
    due = due_duties(schedule, stamps, ctx.now)
    if not due:
        return entries
    lines, missed = zip(*(result_lines(duty, env, ctx.now) for duty in due))
    warnings = [line[2:] for line, miss in zip(lines, missed) if miss] + ctx.degraded_warnings
    name = admiral_role.infrastructure(ctx.policy)["name"]
    if in_quiet_hours(ctx.now, schedule.get("quiet_hours")) and not any(missed):
        _stamp(stamps, due, ctx.now)
        return [*entries, Entry(time=ctx.time, decision="skip", captain=name, skip_reason="quiet-hours",
                                warnings=warnings)]
    entry, retry_id = _wake(ctx, record, due, list(lines), warnings)
    entries.append(entry)
    if entry.decision == "wake":
        _stamp(stamps, due, ctx.now)
        flagged = wake_flagged(due, missed, env, captain_entries)
        entries += noidle_quartermaster.record_duty_wake(ctx, name, entry.wake_id, flagged, retry_id)
    return entries


def _wake(ctx: captain_tick.Context, record: dict, due: list[dict], lines: list[str],
          warnings: list[str]) -> tuple[Entry, str]:
    """Check the quartermaster's preconditions and deliver one wake naming the due duties.

    Return the entry and, for a delivered resend of an ambiguous send, its wake id (spec: Wake Identity).
    """
    quartermaster = admiral_role.infrastructure(ctx.policy)
    name = quartermaster["name"]
    seat = unique_named_seat(ctx.seats, name)
    if seat is None:
        return Entry(time=ctx.time, decision="skip", captain=name, skip_reason="quartermaster-missing",
                     warnings=warnings), ""
    reasons = [f"duty:{duty['name']}" if is_safe_name(duty["name"]) else "duty" for duty in due]
    found = Found(reasons=reasons)
    try:
        box = captain_tick.input_box(ctx, seat)
        skip = captain_tick.precondition_skip(ctx, seat, box, found, record=record, warnings=warnings)
    except FleetError as error:
        return Entry(time=ctx.time, decision="error", captain=name, reasons=reasons, skip_reason=str(error),
                     warnings=warnings), ""
    if skip:
        return Entry(time=ctx.time, decision="skip", captain=name, reasons=reasons, skip_reason=skip,
                     warnings=warnings), ""
    body = WakeBody(reasons=reasons, evidence=["Duty results (read only):", *lines], warnings=warnings)
    wake = captain_tick.Wake(found, body, 0)
    entry = captain_tick.deliver(ctx, {"name": name, "inbox": quartermaster["inbox"]}, record, seat, wake)
    return entry, wake.retry_id


def _stamp(stamps: dict, due: list[dict], now: float) -> None:
    """Record now as each due duty's last wake."""
    for duty in due:
        stamps[duty["name"]] = now
