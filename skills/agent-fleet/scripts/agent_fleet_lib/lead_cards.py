"""Operator cards a lead's tick raises in its work area's fleet decision log, and their desktop notifications.

Spec: Fleet Monitor Daemon (the stuck-input reason), Board and State Writes (R-FLEET-066), and Desktop
Notifications (R-FLEET-063). Every card is opened once per episode and closed by the daemon when the episode ends;
a failed open or close leaves the record unchanged, so the next tick tries again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from . import board, notify, sender
from .degraded import record_change
from .screen import InputBox, draft_hash
from .wakelog import Entry

if TYPE_CHECKING:
    from .lead_tick import Context

BOARD_DEGRADED = "degraded: board unparsable, using last good copy"
BOARD_SKIP = "board-unparsable"
BOARD_RECOVERED = "The board parses again."


def card_entry(ctx: Context, name: str, reason: str, code: int, err: str, *,
               reasons: list[str] | None = None) -> Entry:
    """Return the log entry for one decision-log call: a skip naming reason, or an error when it exited nonzero."""
    if not code:
        return Entry(time=ctx.time, decision="skip", lead=name, reasons=reasons or [], skip_reason=reason)
    return Entry(time=ctx.time, decision="error", lead=name, reasons=reasons or [],
                 skip_reason=f"decision-log exited {code}: {err.strip()}")


def notify_card(ctx: Context, key: str, lead: dict, notice: notify.Notice) -> None:
    """Send the one notification for a card just raised in the lead's fleet log, or for its episode's end."""
    where = str(ctx.decisions.fleet_log(lead["work_area"]))
    notify_alert(ctx, key, notice, where)


def notify_alert(ctx: Context, key: str, notice: notify.Notice, where: str) -> None:
    """Send the one notification for a card or alert file; best effort, after the card is written."""
    if ctx.notifier is None:
        return
    title, body = notify.message(ctx.fleet, notice, where, key)
    ctx.notifier.notify(key, title, body, ctx.now)


def _record_state(ctx: Context, lead: dict, change: Callable[..., None], *args: str) -> list[Entry]:
    """Apply a degraded-state change; an event log that cannot be read or written is an error entry, never a stop."""
    failure = record_change(change, *args)
    return [Entry(time=ctx.time, decision="error", lead=lead["name"], skip_reason=failure)] if failure else []


def ensure_fleet_log(ctx: Context, lead: dict) -> list[Entry]:
    """Create the work area's fleet decision log with init --fleet when it is missing, and log the outcome."""
    path = ctx.decisions.fleet_log(lead["work_area"])
    what = f"fleet decision log init failed for lead {lead['name']}"
    if path.is_file():
        return _record_state(ctx, lead, ctx.degraded.leave, "fleet-monitor", what)
    code, _, err = ctx.decisions.init_log(lead["work_area"])
    if code:
        detail = f"exit {code}: {err.strip()}" if err.strip() else f"exit {code}"
        return [Entry(time=ctx.time, decision="error", lead=lead["name"], reasons=["stuck-input"],
                      skip_reason=f"decision-log init --fleet exited {code}: {err.strip()}; create {path} with "
                                  f"AGENT_WORK_ROOT={lead['work_area']} decision_log.py init --fleet"),
                *_record_state(ctx, lead, ctx.degraded.enter, "fleet-monitor", what, detail)]
    return [*_record_state(ctx, lead, ctx.degraded.leave, "fleet-monitor", what),
            Entry(time=ctx.time, decision="skip", lead=lead["name"], reasons=["stuck-input"],
                  skip_reason=f"decision-log-init: created the fleet decision log {path}")]


def _stuck_key(ctx: Context, lead: dict, digest: str) -> str:
    """Return the key of the stuck-input card for one draft; a changed draft gets a new card."""
    return f"fleet-monitor:{ctx.fleet}:{lead['name']}:stuck-input:{digest}"


def _stuck_entry(ctx: Context, lead: dict, reason: str, code: int, err: str) -> Entry:
    return card_entry(ctx, lead["name"], reason, code, err, reasons=["stuck-input"])


def stuck_input(ctx: Context, lead: dict, record: dict, box: InputBox) -> list[Entry]:
    """Track a draft held for stuck_input_ticks ticks: open one decision-log card per draft, close it when empty."""
    stuck = record.setdefault("stuck", {})
    entries: list[Entry] = []
    if box.empty and stuck.get("key"):
        _close_stuck(ctx, lead, stuck, entries, sender.BOX_EMPTY)
    if not box.draft:
        stuck.pop("hash", None)
        stuck.pop("ticks", None)
        return entries
    digest = draft_hash(box.draft)
    stuck["ticks"] = stuck.get("ticks", 0) + 1 if stuck.get("hash") == digest else 1
    stuck["hash"] = digest
    key = _stuck_key(ctx, lead, digest)
    if stuck["ticks"] >= ctx.policy["prompting"]["stuck_input_ticks"] and stuck.get("key") != key:
        if stuck.get("key") and not _close_stuck(ctx, lead, stuck, entries, sender.DRAFT_CHANGED):
            return entries
        entries += ensure_fleet_log(ctx, lead)
        code, _, err = ctx.decisions.open_card(lead["work_area"], key, lead["name"])
        if not code:
            stuck["key"] = key
            notify_card(ctx, key, lead, notify.Notice(
                "lead input stuck", f"{lead['name']}'s input box has held the same unsubmitted draft for several ticks",
                f"Clear or submit the draft in {lead['name']}'s pane"))
        entries.append(_stuck_entry(ctx, lead, "stuck-input", code, err))
    return entries


def _close_stuck(ctx: Context, lead: dict, stuck: dict, entries: list[Entry], reason: str) -> bool:
    """Close the recorded stuck-input card; forget its key only when the close succeeds, so a failure retries."""
    code, _, err = ctx.decisions.close_card(lead["work_area"], stuck["key"], reason)
    entries.append(_stuck_entry(ctx, lead, "stuck-input-cleared", code, err))
    if code:
        return False
    del stuck["key"]
    return True


def board_card_key(lead: dict) -> str:
    """Return the key of the lead's unparsable-board operator card."""
    return f"board-unparsable:{lead['name']}"


def read_board(ctx: Context, lead: dict, record: dict,
               warnings: list[str]) -> tuple[list[dict] | None, list[Entry]]:
    """Return the lead's tasks, from the last good copy while the board does not parse, and this tick's entries.

    Tasks are None when neither the board nor its good copy parses; the tick is then a board-unparsable skip.
    A missing board is still a FleetError for the caller.
    """
    try:
        tasks, why = board.load_board_or_good(ctx.board)
    except board.BoardUnparsable as error:
        entries = _open_board_card(ctx, lead, record, str(error))
        return None, [*entries, Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason=BOARD_SKIP,
                                      warnings=warnings)]
    if why:
        warnings.append(BOARD_DEGRADED)
        return tasks, _open_board_card(ctx, lead, record, why)
    return tasks, _close_board_card(ctx, lead, record)


def _open_board_card(ctx: Context, lead: dict, record: dict, detail: str) -> list[Entry]:
    """Open the one card of the episode; a failed open leaves no mark, so the next tick tries again."""
    if record.get("board_card"):
        return []
    entries = ensure_fleet_log(ctx, lead)
    code, _, err = ctx.decisions.open_board_card(lead["work_area"], board_card_key(lead), lead["name"], detail)
    if not code:
        record["board_card"] = True
        notify_card(ctx, board_card_key(lead), lead, notify.Notice(
            "task board does not parse",
            f"{lead['name']}'s task board does not parse: {detail}; the daemon reads its last good copy",
            "Repair the board, or restore its last good copy"))
    return [*entries, card_entry(ctx, lead["name"], "board-unparsable-card", code, err)]


def _close_board_card(ctx: Context, lead: dict, record: dict) -> list[Entry]:
    """End the episode: close the card and send the recovery note; a failed close retries next tick."""
    if not record.get("board_card"):
        return []
    code, _, err = ctx.decisions.close_card(lead["work_area"], board_card_key(lead), BOARD_RECOVERED)
    if not code:
        del record["board_card"]
        notify_card(ctx, board_card_key(lead), lead, notify.Notice(
            "task board parses again", f"{lead['name']}'s task board parses again", "No action is needed"))
    return [card_entry(ctx, lead["name"], "board-unparsable-cleared", code, err)]
