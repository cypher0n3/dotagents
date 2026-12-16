"""The lead's no-idle check and escalation ladder, decided by the daemon at the first tick past the window.

Spec: No-Idle Protocol, Escalation Ladder and Self-Coordinating Lead (R-FLEET-049, R-FLEET-051).
"""

from __future__ import annotations

from pathlib import Path

from . import board, content, lead_tick, noidle, noidle_log, sender
from .lead_cards import card_entry, ensure_fleet_log, notify_card
from .errors import FleetError
from .noidle_outcome import board_digest, fleet_cards, lead_outcome
from .reasons import WORKING
from .wakefile import stamp
from .wakelog import Entry
from .yamlio import atomic_write

CLOSED_BY_OUTCOME = "A visible outcome appeared after the no-idle miss."
CLOSED_BY_FOUND = "The daemon found the lead again."
HUNG_UNWOKEN_NOTICE = "its pane is hung before any delivered wake"


def card_key(lead: dict) -> str:
    """Return the key of the lead's no-idle operator card."""
    return f"no-idle:{lead['name']}"


def pick_rung(count: int, is_hung: bool, has_coordinator: bool) -> str:
    """Return the rung for a miss: re-prompt, then coordinator (skipped without one), then operator."""
    if is_hung or count >= 3:
        return "operator"
    if count == 2:
        return "coordinator" if has_coordinator else "operator"
    return "reprompt"


def check_lead(ctx: lead_tick.Context, lead: dict) -> list[Entry]:
    """Decide the lead's open check once its window has closed: reset on an outcome, else climb one rung."""
    name = lead["name"]
    check = ctx.outcome_checks.get(name)
    if not check:
        return _check_hung_unwoken(ctx, lead)
    if ctx.now < float(check["due"]):
        return _retry_hung_card(ctx, lead, check)
    try:
        tasks = board.load_board_or_good(ctx.board)[0]
        cards = fleet_cards(ctx.decisions.fleet_log(lead["work_area"]))
        working = sum(1 for seat in lead_tick.scope(ctx, lead) if seat.state == WORKING)
        outcome = lead_outcome(check, tasks, cards, name, working)
    except FleetError as error:
        return [Entry(time=ctx.time, decision="error", lead=name, skip_reason=f"no-idle check: {error}")]
    if outcome:
        return _reset(ctx, lead, check, outcome)
    return _miss(ctx, lead, check, board_digest(tasks))


def _check_hung_unwoken(ctx: lead_tick.Context, lead: dict) -> list[Entry]:
    """Card a lead hung for one window before any delivered wake, opening a check that keeps the card's episode.

    A missing lead has its own card (check_missing_lead), so it is left to that.
    """
    name = lead["name"]
    if not noidle.hung(ctx, name) or name in ctx.lead_missing:
        return []
    try:
        tasks = board.load_board_or_good(ctx.board)[0]
    except FleetError as error:
        return [Entry(time=ctx.time, decision="error", lead=name, skip_reason=f"no-idle check: {error}")]
    count, entries = noidle.hung_unwoken_miss(ctx, name)
    if entries:
        return entries
    if not count:
        return [Entry(time=ctx.time, decision="skip", lead=name, skip_reason="no-idle-miss already written")]
    check = {**noidle.new_check(ctx, noidle.HUNG_UNWOKEN, board_digest(tasks)), "card": False}
    ctx.outcome_checks[name] = check
    return _open_hung_card(ctx, lead, check)


def _retry_hung_card(ctx: lead_tick.Context, lead: dict, check: dict) -> list[Entry]:
    """Retry a failed hung-before-any-wake card on every tick until it opens, writing no further MISS line."""
    if check["reason"] != noidle.HUNG_UNWOKEN or check.get("card"):
        return []
    return _open_hung_card(ctx, lead, check)


def _open_hung_card(ctx: lead_tick.Context, lead: dict, check: dict) -> list[Entry]:
    """Open the no-idle card saying the pane hung before any delivered wake; a failure is an error entry."""
    entries = ensure_fleet_log(ctx, lead)
    code, _, err = ctx.decisions.open_hung_lead_card(lead["work_area"], card_key(lead), lead["name"])
    if not code:
        check["card"] = True
        notify_card(ctx, card_key(lead), lead, HUNG_UNWOKEN_NOTICE)
    entries.append(card_entry(ctx, lead["name"], "no-idle-operator", code, err))
    return entries


def _reset(ctx: lead_tick.Context, lead: dict, check: dict, outcome: str) -> list[Entry]:
    """Write CHECKED, which resets the ladder, end the check, and close its operator card if one is open."""
    name = lead["name"]
    entries = noidle.event(ctx, name, noidle_log.checked(name, check["reason"], outcome))
    if entries:
        return entries
    del ctx.outcome_checks[name]
    if check.get("card"):
        code, _, err = ctx.decisions.close_card(lead["work_area"], card_key(lead), CLOSED_BY_OUTCOME)
        entries.append(card_entry(ctx, name, "no-idle-cleared", code, err))
    return entries


def _miss(ctx: lead_tick.Context, lead: dict, check: dict, digest: str) -> list[Entry]:
    """Write MISS before acting, take the rung, and start the next window from now.

    The count is read and MISS written under the event log lock, and a window some other check already decided
    writes nothing, so one window never logs two MISS lines (R-FLEET-049).
    """
    name = lead["name"]
    is_hung = noidle.hung(ctx, name)
    ladder = {"count": 0, "rung": ""}

    def choose(lines: list[str]) -> str | None:
        if noidle_log.decided_since(lines, name, check["due"]):
            return None
        ladder["count"] = noidle_log.miss_count(lines, name) + 1
        ladder["rung"] = pick_rung(ladder["count"], is_hung, bool(lead.get("coordinator_inbox")))
        return noidle_log.miss(ladder["count"], name, check["reason"], ladder["rung"])

    line, entries = noidle.ladder_event(ctx, name, choose)
    if entries:
        return entries
    rung, count = ladder["rung"], ladder["count"]
    check.update(noidle.new_check(ctx, check["reason"], digest), violation=rung == "reprompt",
                 card=bool(check.get("card")))
    if not line:
        return [Entry(time=ctx.time, decision="skip", lead=name, skip_reason="no-idle-miss already written")]
    if rung == "coordinator":
        entries += _alert_coordinator(ctx, lead, check["reason"], count)
    elif rung == "operator":
        entries += _alert_operator(ctx, lead, check, count)
    return entries


def _alert_coordinator(ctx: lead_tick.Context, lead: dict, reason: str, count: int) -> list[Entry]:
    """Notify the named coordinator under Safe-Send Integration, or report an unaddressable escalation."""
    target = lead.get("coordinator")
    if not target:
        return [Entry(time=ctx.time, decision="error", lead=lead["name"],
                      skip_reason="no-idle coordinator has no addressable recipient; escalate to operator")]
    seat = next((seat for seat in ctx.seats if seat.name == target), None)
    kind = {**(ctx.kinds.get(seat.kind) or {}), "name": seat.kind} if seat else {"name": "unknown"}
    text = (f"no-idle: lead {lead['name']} missed {count} outcome windows after a {reason} wake.\n"
            f"From: fleet-monitor daemon of fleet {ctx.fleet}.\n"
            "You may steer or restart the lead.\n")
    try:
        line = content.inline(text, kind)
        if line is None:
            path = Path(lead["coordinator_inbox"]) / f"{stamp(ctx.now)}-no-idle-{lead['name']}.md"
            atomic_write(path, text)
            line = content.pointer(sender.report_ping(str(path)), kind)
        result = ctx.gate.prompt(target, line, kind)
    except (OSError, FleetError) as error:
        return [Entry(time=ctx.time, decision="error", lead=lead["name"],
                      skip_reason=f"no-idle coordinator notification failed: {error}; escalate to operator")]
    return [Entry(time=ctx.time, decision="error" if result.code else "skip", lead=lead["name"],
                  skip_reason=f"no-idle-coordinator-ping: {target}: {result.outcome}"
                              + ("; notification pending, escalate to operator" if result.code else ""),
                  send={"exit": result.code, "kept": result.kept, "tier": result.tier})]


def _alert_operator(ctx: lead_tick.Context, lead: dict, check: dict, count: int) -> list[Entry]:
    """Open the one no-idle card in the lead's fleet log; the daemon closes it when an outcome appears."""
    if check.get("card"):
        return [Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason="no-idle-operator (card open)")]
    if check["reason"] == noidle.HUNG_UNWOKEN:
        return _open_hung_card(ctx, lead, check)
    entries = ensure_fleet_log(ctx, lead)
    code, _, err = ctx.decisions.open_no_idle_card(lead["work_area"], card_key(lead), lead["name"],
                                                   check["reason"], count)
    text = (f"missed {count} no-idle outcome windows after a {check['reason']} wake"
            + (" and its pane is hung" if noidle.hung(ctx, lead["name"]) else ""))
    if not code:
        check["card"] = True
        notify_card(ctx, card_key(lead), lead, text)
    entries.append(card_entry(ctx, lead["name"], "no-idle-operator", code, err))
    return entries


def missing_card_key(lead: dict, refire: int = 0) -> str:
    """Return the key of the lead's missing-lead operator card; each re-fire adds its count."""
    return f"lead-missing:{lead['name']}" + (f":{refire}" if refire else "")


def refire_seconds(policy: dict) -> float:
    """Return no_idle.missing_lead_refire_hours in seconds; the mapping and the key are optional, default 4."""
    return int((policy.get("no_idle") or {}).get("missing_lead_refire_hours", 4)) * 3600


def check_missing_lead(ctx: lead_tick.Context, lead: dict) -> list[Entry]:
    """Open a missing-lead card at the first full window and again each re-fire interval; close them once found.

    Spec: Escalation Ladder, the missing-lead paragraphs (R-FLEET-049).
    """
    episode = ctx.lead_missing.get(lead["name"])
    if not episode:
        return []
    if episode["found"]:
        return _close_missing(ctx, lead, episode)
    cards = episode.setdefault("cards", [])
    due = float(episode["since"]) + noidle.window(ctx.policy) if not cards else \
        float(episode["card_at"]) + refire_seconds(ctx.policy)
    if ctx.now < due:
        return []
    entries = ensure_fleet_log(ctx, lead)
    detail = "; ".join([lead_tick.missing_reason(ctx, lead).removeprefix("lead-missing: "), *episode["warnings"]])
    key = missing_card_key(lead, len(cards))
    code, _, err = ctx.decisions.open_lead_missing_card(lead["work_area"], key, lead["name"], detail)
    if not code:
        cards.append(key)
        episode["card_at"] = ctx.now
        notify_card(ctx, key, lead, f"lead missing: {detail}")
    entries.append(card_entry(ctx, lead["name"], "lead-missing-operator", code, err))
    return entries


def _close_missing(ctx: lead_tick.Context, lead: dict, episode: dict) -> list[Entry]:
    """End the episode by closing each of its cards; a card that fails to close keeps the episode for a retry."""
    entries = []
    for key in list(episode.get("cards") or []):
        code, _, err = ctx.decisions.close_card(lead["work_area"], key, CLOSED_BY_FOUND)
        if not code:
            episode["cards"].remove(key)
        entries.append(card_entry(ctx, lead["name"], "lead-missing-cleared", code, err))
    if not episode.get("cards"):
        del ctx.lead_missing[lead["name"]]
        if entries:
            notify_card(ctx, missing_card_key(lead), lead, "the daemon found the lead again", recovered=True)
    return entries
