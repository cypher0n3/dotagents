"""The coordinator's no-idle check on its duty wakes and its two-rung ladder, which ends with the operator.

Spec: No-Idle Protocol, Outcome Checks and Escalation Ladder (R-FLEET-050).
"""

from __future__ import annotations

from pathlib import Path

from . import alerts, lead_tick, noidle, noidle_log, notify
from .errors import FleetError
from .lead_cards import notify_alert
from .wakefile import SUFFIX, WakeBody
from .wakelog import Entry

DUTY = "duty"


def wake_id(wake_file: str) -> str:
    """Return a wake file's id: its name without the directory and the -wake.md suffix."""
    return Path(wake_file).name.removesuffix(SUFFIX)


def pick_rung(count: int, is_hung: bool) -> str:
    """Return the coordinator's rung: re-prompt on the first miss, then the operator."""
    return "operator" if is_hung or count >= 2 else "reprompt"


def record_duty_wake(ctx: lead_tick.Context, name: str, wake_file: str, flagged: bool,
                     retry_id: str = "") -> list[Entry]:
    """Open the coordinator's check for a delivered duty wake, or add the wake to the open one.

    A resent wake id writes REVIEW-RETRY in place of REVIEW-WAKE (spec: Wake Identity).
    """
    open_check = ctx.outcome_checks.get(name)
    if open_check:
        open_check["ids"] = [*open_check["ids"], wake_id(wake_file)]
        open_check["flagged"] = bool(open_check.get("flagged")) or flagged
    else:
        ctx.outcome_checks[name] = {**noidle.new_check(ctx, DUTY), "ids": [wake_id(wake_file)], "flagged": flagged}
    line = noidle_log.review_retry(name, retry_id) if retry_id else noidle_log.review_wake(name, DUTY, wake_file)
    return noidle.event(ctx, name, line)


def decide(ctx: lead_tick.Context) -> list[Entry]:
    """Track the coordinator's pane and decide its open check once the window has closed."""
    coordinator = ctx.policy["coordinator"]
    name = coordinator["name"]
    seat = next((seat for seat in ctx.seats if seat.name == name), None)
    noidle.note_pane(ctx, name, seat is not None and seat.state not in noidle.HUNG_STATES)
    open_check = ctx.outcome_checks.get(name)
    if not open_check:
        return _hung_unwoken(ctx, coordinator)
    if ctx.now < float(open_check["due"]):
        return _retry_hung_alert(ctx, coordinator, open_check)
    is_hung = noidle.hung(ctx, name)
    ladder = {"count": 0, "rung": ""}

    def choose(lines: list[str]) -> str | None:
        if noidle_log.decided_since(lines, name, open_check["due"]):
            return None
        if noidle_log.coordinator_outcome(lines, name, open_check["ids"], open_check["wake"], open_check["flagged"]):
            return noidle_log.checked(name, DUTY, "coordinator-line")
        ladder["count"] = noidle_log.miss_count(lines, name) + 1
        ladder["rung"] = pick_rung(ladder["count"], is_hung)
        return noidle_log.miss(ladder["count"], name, DUTY, ladder["rung"])

    line, entries = noidle.ladder_event(ctx, name, choose)
    if entries:
        return entries
    if line and not ladder["count"]:
        del ctx.outcome_checks[name]
        return []
    rung, count = ladder["rung"], ladder["count"]
    open_check.update(wake=ctx.now, due=ctx.now + noidle.window(ctx.policy), violation=rung == "reprompt")
    if rung == "operator" and not open_check.get("alerted"):
        entry = _alert_operator(ctx, coordinator, (open_check["ids"] or [""])[-1], count)
        open_check["alerted"] = entry.decision != "error"
        entries.append(entry)
    if open_check.pop("owed_miss", None) and not open_check.get("alerted"):
        open_check["owed_miss"] = count
    return entries


def _hung_unwoken(ctx: lead_tick.Context, coordinator: dict) -> list[Entry]:
    """Alert the operator for a coordinator hung one window before any delivered duty wake, once per episode.

    The check opened here holds the episode: a later duty wake joins it, and its OUTCOME line ends it. A failed
    alert leaves owed_miss, the count of the newest MISS line, for _retry_hung_alert.
    """
    name = coordinator["name"]
    if not noidle.hung(ctx, name):
        return []
    count, entries = noidle.hung_unwoken_miss(ctx, name)
    if entries or not count:
        return entries
    entry = _alert_operator(ctx, coordinator, "", count)
    open_check = {**noidle.new_check(ctx, DUTY), "ids": [], "flagged": False, "alerted": entry.decision != "error"}
    if not open_check["alerted"]:
        open_check["owed_miss"] = count
    ctx.outcome_checks[name] = open_check
    return [entry]


def _retry_hung_alert(ctx: lead_tick.Context, coordinator: dict, open_check: dict) -> list[Entry]:
    """Retry a failed hung-before-any-wake alert on every tick until it is written, writing no further MISS line."""
    if open_check.get("alerted") or "owed_miss" not in open_check:
        return []
    entry = _alert_operator(ctx, coordinator, (open_check["ids"] or [""])[-1], open_check["owed_miss"])
    if entry.decision != "error":
        open_check["alerted"] = True
        del open_check["owed_miss"]
    return [entry]


def _alert_operator(ctx: lead_tick.Context, coordinator: dict, last_id: str, count: int) -> Entry:
    """Write the episode's keyed alert file to operator_inbox naming the coordinator, wake id, and miss count."""
    name = coordinator["name"]
    key = f"coordinator-alert:{name}:{alerts.alert_stamp(ctx.now)}"
    missed = f"last duty wake {last_id}" if last_id else "its pane hung before any delivered duty wake"
    text = (f"no-idle: coordinator {name} missed {count} outcome windows; {missed}.\n"
            f"From: fleet-monitor daemon of fleet {ctx.fleet}. Inspect the coordinator.\n")
    inbox = Path(coordinator["operator_inbox"])
    try:
        path = alerts.write_alert(inbox, key, ctx.now, text)
    except (OSError, FleetError) as error:
        return Entry(time=ctx.time, decision="error", lead=name,
                     skip_reason=f"no-idle operator alert not written to {inbox}: {error}")
    notify_alert(ctx, key, notify.Notice(
        "coordinator missing outcomes", f"coordinator {name} missed {count} outcome windows; {missed}",
        f"Inspect {name}'s pane, then steer or restart it"), str(path))
    return Entry(time=ctx.time, decision="skip", lead=name, skip_reason=f"no-idle-operator: {path}")


def retry_violation(ctx: lead_tick.Context, record: dict) -> list[Entry]:
    """Deliver a pending violation duty wake under the normal preconditions; a blocked one is retried next tick."""
    coordinator = ctx.policy["coordinator"]
    name = coordinator["name"]
    open_check = ctx.outcome_checks.get(name) or {}
    seat = next((seat for seat in ctx.seats if seat.name == name), None)
    if not open_check.get("violation") or seat is None:
        return []
    found = noidle.violation_found(f"duty wake {open_check['ids'][-1]}")
    try:
        box = lead_tick.input_box(ctx, seat)
        skip = lead_tick.precondition_skip(ctx, seat, box, found, record=record, warnings=[])
    except FleetError as error:
        return [Entry(time=ctx.time, decision="error", lead=name, reasons=found.reasons, skip_reason=str(error))]
    if skip:
        return [Entry(time=ctx.time, decision="skip", lead=name, reasons=found.reasons, skip_reason=skip)]
    body = WakeBody(reasons=found.reasons, evidence=found.evidence)
    entry = lead_tick.deliver(ctx, {"name": name, "inbox": coordinator["inbox"]}, record, seat,
                              lead_tick.Wake(found, body, 0))
    if entry.decision != "wake":
        return [entry]
    open_check.update(violation=False, ids=[*open_check["ids"], wake_id(entry.wake_id)])
    return [entry, *noidle.event(ctx, name, noidle_log.review_wake(name, noidle.VIOLATION, entry.wake_id))]
