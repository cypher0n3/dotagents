"""The captain's no-idle check and escalation ladder, decided by the daemon at the first tick past the window.

Spec: No-Idle Protocol, Escalation Ladder and Self-Coordinating Captain (R-FLEET-049, R-FLEET-051).
"""

from __future__ import annotations

import threading
from pathlib import Path

from . import (admiral_role, board, content, excerpt, captain_capacity, captain_find, captain_tick, noidle, noidle_log,
               notify, sender)
from .captain_cards import card_entry, ensure_fleet_log, notify_card
from .errors import FleetError
from .herdr import unique_named_seat
from .noidle_outcome import board_digest, fleet_cards, captain_outcome
from .reasons import WORKING
from .wakefile import stamp
from .wakelog import Entry
from .yamlio import atomic_write

# How long a hung captain's notification waits for its pane's last output, and how many lines it reads.
TAIL_SECONDS = 1.0
READ_LINES = 20
CLOSED_BY_OUTCOME = "A visible outcome appeared after the no-idle miss."
CLOSED_BY_FOUND = "The daemon found the captain again."


def card_key(captain: dict) -> str:
    """Return the key of the captain's no-idle operator card."""
    return f"no-idle:{captain['name']}"


def pick_rung(count: int, is_hung: bool, has_admiral: bool) -> str:
    """Return the rung for a miss: re-prompt, then admiral (skipped without one), then operator."""
    if is_hung or count >= 3:
        return "operator"
    if count == 2:
        return "admiral" if has_admiral else "operator"
    return "reprompt"


def check_captain(ctx: captain_tick.Context, captain: dict) -> list[Entry]:
    """Decide the captain's open check once its window has closed: reset on an outcome, else climb one rung."""
    name = captain["name"]
    check = ctx.outcome_checks.get(name)
    if not check:
        return _check_hung_unwoken(ctx, captain)
    if captain_find.workers_unknown(ctx, captain):
        return [_unknown_workers(ctx, captain)]
    if _fleet_full(ctx, captain) and check["reason"] != noidle.HUNG_UNWOKEN:
        return _reset(ctx, captain, check, "fleet full")
    if ctx.now < float(check["due"]) and not check.get("violation"):
        return _retry_hung_card(ctx, captain, check)
    try:
        tasks, outcome = _outcome(ctx, captain, check)
    except FleetError as error:
        return [Entry(time=ctx.time, decision="error", captain=name, skip_reason=f"no-idle check: {error}")]
    if outcome:
        return _reset(ctx, captain, check, outcome)
    if check.get("violation") and not noidle.hung(ctx, name):
        return []
    return _miss(ctx, captain, check, board_digest(tasks))


def _unknown_workers(ctx: captain_tick.Context, captain: dict) -> Entry:
    """Return the skip entry for a captain whose worker count cannot be known, carrying the reason as a warning."""
    return Entry(time=ctx.time, decision="skip", captain=captain["name"],
                 skip_reason="no-idle check: worker count unknown",
                 warnings=captain_find.worker_workspaces(ctx, captain)[1]
                 or [captain_find.worker_conflict(ctx, captain)])


def _working(ctx: captain_tick.Context, captain: dict) -> int:
    """Return how many of the captain's seats are working."""
    return sum(1 for seat in captain_tick.scope(ctx, captain) if seat.state == WORKING)


def _fleet_full(ctx: captain_tick.Context, captain: dict) -> bool:
    """Return whether the fleet is at capacity or the captain's working seats reach the working cap."""
    capacity = ctx.capacity if ctx.capacity is not None else captain_capacity.read(ctx, [])
    return capacity.full or bool(captain_capacity.working_cap(ctx.policy, _working(ctx, captain)))


def _outcome(ctx: captain_tick.Context, captain: dict, check: dict) -> tuple[list, str]:
    """Return the board's tasks and the check's outcome ('' when none); raise FleetError on an unreadable source."""
    tasks = board.load_board_or_good(ctx.board)[0]
    cards = fleet_cards(ctx.decisions.fleet_log(captain["work_area"]))
    working = _working(ctx, captain)
    outcome = captain_outcome(check, tasks, cards, captain["name"], working)
    if working >= ctx.policy["gates"]["min_other_agents_working"] and check["reason"] != noidle.HUNG_UNWOKEN:
        outcome = outcome or "minimum working agents reached"
    return tasks, outcome


def hung_notice(ctx: captain_tick.Context, name: str) -> notify.Notice:
    """Return the notice for a captain hung before any delivered wake: how long its pane has been hung, and its last
    output when herdr returns it in time (Desktop Notifications, Notifications Carry Detail)."""
    since = ctx.pane_bad.get(name)
    held = f" for {int((ctx.now - since) // 60)} min" if since is not None else ""
    output = last_output(ctx, name) if ctx.policy["notify"]["hung_excerpt"] else ""
    return notify.Notice("captain not responding", f"{name} has not responded{held} before any delivered wake",
                         f"Check its pane, or run fleet_agents.py agent relaunch {name}", excerpt=output)


def last_output(ctx: captain_tick.Context, name: str) -> str:
    """Return the captain pane's excerpt, its last real lines cut short, or '' when herdr does not return them within
    TAIL_SECONDS or cannot read the pane."""
    try:
        seat = unique_named_seat(ctx.seats, name)
    except FleetError:
        return ""
    if seat is None:
        return ""
    read: list[list[str]] = []

    def tail() -> None:
        try:
            read.append(ctx.herdr.tail(seat.pane, READ_LINES))
        except FleetError:
            pass

    # A slow herdr must not hold up the notification, so the read runs in a thread the tick stops waiting for.
    reader = threading.Thread(target=tail, daemon=True)
    reader.start()
    reader.join(TAIL_SECONDS)
    return excerpt.excerpt(read[0] if read else [])


def _check_hung_unwoken(ctx: captain_tick.Context, captain: dict) -> list[Entry]:
    """Card a captain hung for one window before any delivered wake, opening a check that keeps the card's episode.

    A missing captain has its own card (check_missing_captain), so it is left to that.
    """
    name = captain["name"]
    if not noidle.hung(ctx, name) or name in ctx.captain_missing:
        return []
    try:
        tasks = board.load_board_or_good(ctx.board)[0]
    except FleetError as error:
        return [Entry(time=ctx.time, decision="error", captain=name, skip_reason=f"no-idle check: {error}")]
    count, entries = noidle.hung_unwoken_miss(ctx, name)
    if entries:
        return entries
    if not count:
        return [Entry(time=ctx.time, decision="skip", captain=name, skip_reason="no-idle-miss already written")]
    check = {**noidle.new_check(ctx, noidle.HUNG_UNWOKEN, board_digest(tasks)), "card": False}
    ctx.outcome_checks[name] = check
    return _open_hung_card(ctx, captain, check)


def _retry_hung_card(ctx: captain_tick.Context, captain: dict, check: dict) -> list[Entry]:
    """Retry a failed hung-before-any-wake card on every tick until it opens, writing no further MISS line."""
    if check["reason"] != noidle.HUNG_UNWOKEN or check.get("card"):
        return []
    return _open_hung_card(ctx, captain, check)


def _open_hung_card(ctx: captain_tick.Context, captain: dict, check: dict) -> list[Entry]:
    """Open the no-idle card saying the pane hung before any delivered wake; a failure is an error entry."""
    entries = ensure_fleet_log(ctx, captain)
    code, _, err = ctx.decisions.open_hung_captain_card(captain["work_area"], card_key(captain), captain["name"])
    if not code:
        check["card"] = True
        notify_card(ctx, card_key(captain), captain, hung_notice(ctx, captain["name"]))
    entries.append(card_entry(ctx, captain["name"], "no-idle-operator", code, err))
    return entries


def _reset(ctx: captain_tick.Context, captain: dict, check: dict, outcome: str) -> list[Entry]:
    """Write CHECKED, which resets the ladder, end the check, and close its operator card if one is open."""
    name = captain["name"]
    entries = noidle.event(ctx, name, noidle_log.checked(name, check["reason"], outcome))
    if entries:
        return entries
    del ctx.outcome_checks[name]
    if check.get("card"):
        code, _, err = ctx.decisions.close_card(captain["work_area"], card_key(captain), CLOSED_BY_OUTCOME)
        entries.append(card_entry(ctx, name, "no-idle-cleared", code, err))
    return entries


def _miss(ctx: captain_tick.Context, captain: dict, check: dict, digest: str) -> list[Entry]:
    """Write MISS before acting; the first rung waits for reminder delivery before its next window.

    The count is read and MISS written under the event log lock, and a window some other check already decided
    writes nothing, so one window never logs two MISS lines (R-FLEET-049).
    """
    captain = admiral_role.escalation(ctx.policy, captain)
    name = captain["name"]
    is_hung = noidle.hung(ctx, name)
    admiral = bool(captain.get("admiral_inbox"))
    line, count, rung, entries = noidle.climb(ctx, name, check["reason"], check["due"],
                                              lambda number: pick_rung(number, is_hung, admiral))
    if entries:
        return entries
    check.update(noidle.new_check(ctx, check["reason"], digest), violation=rung == "reprompt",
                 card=bool(check.get("card")))
    if not line:
        return [Entry(time=ctx.time, decision="skip", captain=name, skip_reason="no-idle-miss already written")]
    if rung == "admiral":
        entries += _alert_admiral(ctx, captain, check["reason"], count)
    elif rung == "operator":
        entries += _alert_operator(ctx, captain, check, count)
    return entries


def _alert_admiral(ctx: captain_tick.Context, captain: dict, reason: str, count: int) -> list[Entry]:
    """Notify the named admiral under Safe-Send Integration, or report an unaddressable escalation."""
    target = captain.get("admiral")
    if not target:
        return [Entry(time=ctx.time, decision="error", captain=captain["name"],
                      skip_reason="no-idle admiral has no addressable recipient; escalate to operator")]
    text = (f"no-idle: captain {captain['name']} missed {count} outcome windows after a {reason} wake.\n"
            f"From: fleet-monitor daemon of fleet {ctx.fleet}.\n"
            "You may steer or restart the captain.\n")
    try:
        seat = unique_named_seat(ctx.seats, target)
        kind = {**(ctx.kinds.get(seat.kind) or {}), "name": seat.kind} if seat else {"name": "unknown"}
        line = content.inline(text, kind)
        if line is None:
            path = Path(captain["admiral_inbox"]) / f"{stamp(ctx.now)}-no-idle-{captain['name']}.md"
            atomic_write(path, text)
            line = content.pointer(sender.report_ping(str(path)), kind)
        result = ctx.gate.prompt(target, line, kind)
    except (OSError, FleetError) as error:
        return [Entry(time=ctx.time, decision="error", captain=captain["name"],
                      skip_reason=f"no-idle admiral notification failed: {error}; escalate to operator")]
    return [Entry(time=ctx.time, decision="error" if result.code else "skip", captain=captain["name"],
                  skip_reason=f"no-idle-admiral-ping: {target}: {result.outcome}"
                              + ("; notification pending, escalate to operator" if result.code else ""),
                  send={"exit": result.code, "kept": result.kept, "tier": result.tier})]


def _alert_operator(ctx: captain_tick.Context, captain: dict, check: dict, count: int) -> list[Entry]:
    """Open the one no-idle card in the captain's fleet log; the daemon closes it when an outcome appears."""
    if check.get("card"):
        return [Entry(time=ctx.time, decision="skip", captain=captain["name"],
                      skip_reason="no-idle-operator (card open)")]
    if check["reason"] == noidle.HUNG_UNWOKEN:
        return _open_hung_card(ctx, captain, check)
    entries = ensure_fleet_log(ctx, captain)
    code, _, err = ctx.decisions.open_no_idle_card(captain["work_area"], card_key(captain), captain["name"],
                                                   check["reason"], count)
    notice = notify.Notice(
        "captain missing outcomes",
        f"{captain['name']} missed {count} no-idle outcome windows after a {check['reason']} wake"
        + (" and its pane is hung" if noidle.hung(ctx, captain["name"]) else ""),
        f"Inspect {captain['name']}'s pane, then steer or restart it")
    if not code:
        check["card"] = True
        notify_card(ctx, card_key(captain), captain, notice)
    entries.append(card_entry(ctx, captain["name"], "no-idle-operator", code, err))
    return entries


def missing_card_key(captain: dict, refire: int = 0) -> str:
    """Return the key of the captain's missing-captain operator card; each re-fire adds its count."""
    return f"captain-missing:{captain['name']}" + (f":{refire}" if refire else "")


def refire_seconds(policy: dict) -> float:
    """Return no_idle.missing_captain_refire_hours of a validated policy in seconds."""
    return int(policy["no_idle"]["missing_captain_refire_hours"]) * 3600


def check_missing_captain(ctx: captain_tick.Context, captain: dict) -> list[Entry]:
    """Open a missing-captain card at the first full window and again each re-fire interval; close them once found.

    Spec: Escalation Ladder, the missing-captain paragraphs (R-FLEET-049).
    """
    episode = ctx.captain_missing.get(captain["name"])
    if not episode:
        return []
    if episode["found"]:
        return _close_missing(ctx, captain, episode)
    cards = episode.setdefault("cards", [])
    due = float(episode["since"]) + noidle.window(ctx.policy) if not cards else \
        float(episode["card_at"]) + refire_seconds(ctx.policy)
    if ctx.now < due:
        return []
    entries = ensure_fleet_log(ctx, captain)
    missing = captain_tick.missing_reason(ctx, captain).removeprefix("captain-missing: ")
    detail = "; ".join([missing, *episode["warnings"]])
    key = missing_card_key(captain, len(cards))
    code, _, err = ctx.decisions.open_captain_missing_card(captain["work_area"], key, captain["name"], detail)
    if not code:
        cards.append(key)
        episode["card_at"] = ctx.now
        notify_card(ctx, key, captain, notify.Notice(
            "captain missing", f"{captain['name']} has been missing for one outcome window: {detail}",
            f"Rename {captain['name']}'s herdr pane, or update captains[].name in the policy"))
    entries.append(card_entry(ctx, captain["name"], "captain-missing-operator", code, err))
    return entries


def _close_missing(ctx: captain_tick.Context, captain: dict, episode: dict) -> list[Entry]:
    """End the episode by closing each of its cards; a card that fails to close keeps the episode for a retry."""
    entries = []
    for key in list(episode.get("cards") or []):
        code, _, err = ctx.decisions.close_card(captain["work_area"], key, CLOSED_BY_FOUND)
        if not code:
            episode["cards"].remove(key)
        entries.append(card_entry(ctx, captain["name"], "captain-missing-cleared", code, err))
    if not episode.get("cards"):
        del ctx.captain_missing[captain["name"]]
        if entries:
            notify_card(ctx, missing_card_key(captain), captain, notify.Notice(
                "captain found again", f"the daemon found {captain['name']} again", "No action is needed"))
    return entries
