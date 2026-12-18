"""No-idle outcome checks: the window, hung-pane tracking, and opening a check when a wake is delivered.

Spec: No-Idle Protocol, Outcome Checks and Escalation Ladder (R-FLEET-048, R-FLEET-049, R-FLEET-050).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, NamedTuple

from . import eventlog, noidle_log
from .errors import FleetError
from .noidle_outcome import board_digest
from .reasons import Found
from .wakelog import Entry

if TYPE_CHECKING:
    from .captain_tick import Context

VIOLATION = "no-idle-violation"
HUNG_STATES = frozenset({"blocked", "unknown"})
HUNG_UNWOKEN = "hung-unwoken"


def window(policy: dict) -> float:
    """Return no_idle.outcome_window_minutes of a validated policy in seconds."""
    return int(policy["no_idle"]["outcome_window_minutes"]) * 60


def note_pane(ctx: Context, name: str, readable: bool) -> None:
    """Track, in memory only, since when a pane has been blocked, unknown, missing, or unreadable."""
    if readable:
        ctx.pane_bad.pop(name, None)
    else:
        ctx.pane_bad.setdefault(name, ctx.now)


def hung(ctx: Context, name: str) -> bool:
    """Return whether the pane has been hung or unreadable continuously for one outcome window."""
    since = ctx.pane_bad.get(name)
    return since is not None and ctx.now - since >= window(ctx.policy)


def _not_written(ctx: Context, name: str, error: FleetError) -> list[Entry]:
    """Return the error entry for a ladder line the event log refused."""
    return [Entry(time=ctx.time, decision="error", captain=name, skip_reason=f"no-idle line not written: {error}")]


def event(ctx: Context, name: str, text: str) -> list[Entry]:
    """Write one ladder line; a log that cannot be written is an error entry, never a stop."""
    try:
        ctx.event(text)
    except FleetError as error:
        return _not_written(ctx, name, error)
    return []


def ladder_event(ctx: Context, name: str, decide: Callable[[list[str]], str | None]) -> tuple[str, list[Entry]]:
    """Read every kept event log line, decide the ladder line, and write it under one lock.

    Return the line written (empty when decide wrote nothing) and any error entry; the lock keeps two checks of
    one window from both writing a MISS.
    """
    try:
        line = eventlog.decide_append(ctx.event_log, decide, ctx.now, eventlog.limits(ctx.policy), history=True)
    except FleetError as error:
        return "", _not_written(ctx, name, error)
    return line, []


class Climb(NamedTuple):
    """What one ladder step wrote: the line (empty when nothing), the MISS count and rung (0 and "" when no MISS),
    and any error entry."""

    line: str
    count: int
    rung: str
    entries: list[Entry]


def climb(ctx: Context, name: str, reason: str, due: float, pick_rung: Callable[[int], str], *,
          settled: Callable[[list[str]], str | None] = lambda _lines: None) -> Climb:
    """Write the next MISS for the window that closed at due, unless a ladder line since due already decided it.

    settled may return a closing line, such as CHECKED, to write instead of a MISS; pick_rung maps the MISS count to
    the rung its line names.
    """
    ladder = {"count": 0, "rung": ""}

    def choose(lines: list[str]) -> str | None:
        if noidle_log.decided_since(lines, name, due, reason):
            return None
        closing = settled(lines)
        if closing:
            return closing
        ladder["count"] = noidle_log.miss_count(lines, name, reason) + 1
        ladder["rung"] = pick_rung(ladder["count"])
        return noidle_log.miss(ladder["count"], name, reason, ladder["rung"])

    line, entries = ladder_event(ctx, name, choose)
    return Climb(line, int(ladder["count"]), str(ladder["rung"]), entries)


def hung_unwoken_miss(ctx: Context, name: str, *, reason: str = HUNG_UNWOKEN) -> tuple[int, list[Entry]]:
    """Write the operator-rung MISS for a pane hung one window before any delivered wake, once per episode.

    Return the miss count written, 0 when nothing was written, and any error entry. The line counts like any MISS,
    so the next window resumes the count; any ladder line written since the pane became hung means another check
    already decided it, and nothing is written.
    """
    step = climb(ctx, name, reason, ctx.pane_bad[name] + window(ctx.policy), lambda _count: "operator")
    return (step.count if step.line else 0), step.entries


def violation_found(missed: str) -> Found:
    """Return the no-idle-violation reason, naming the outcome missed in its evidence."""
    return Found(reasons=[VIOLATION], evidence=[f"Missed outcome: {missed}"])


def new_check(ctx: Context, reason: str, digest: str = "") -> dict:
    """Return an outcome check that starts now and is due one window later."""
    return {"reason": reason, "wake": ctx.now, "due": ctx.now + window(ctx.policy), "digest": digest}


def record_captain_wake(ctx: Context, name: str, reasons: list[str], wake_file: str, tasks: list[dict], *,
                        retry_id: str = "", eligible: bool = True) -> list[Entry]:
    """Open a check for an eligible delivered wake, or start the second window on reminder delivery.

    Reminder content shares the open ladder; a retried wake id writes REVIEW-RETRY instead, so a wake
    counts once (spec: Wake Identity).
    """
    def line(reason: str) -> str:
        if retry_id:
            return noidle_log.review_retry(name, retry_id)
        return noidle_log.review_wake(name, reason, wake_file)

    check = ctx.outcome_checks.get(name)
    entries: list[Entry] = []
    if not eligible:
        return entries
    if check and check.get("violation"):
        check.update(new_check(ctx, check["reason"], board_digest(tasks)))
        check["violation"] = False
        entries += event(ctx, name, line(VIOLATION))
        return entries
    reason = reasons[0]
    if check and not retry_id:
        return entries
    if not check:
        ctx.outcome_checks[name] = new_check(ctx, reason, board_digest(tasks))
    return entries + event(ctx, name, line(reason))
