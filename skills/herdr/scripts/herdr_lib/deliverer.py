"""The background deliverer: send one pane's saved messages, oldest first, until none wait.

It runs every check the caller runs on every attempt (references/safe-send.md, Background Delivery), and it
works only through the pane's saved-message store: claim, mark_sent, kill, and sweep; it keeps no queue.
It reads the clock through commands.time, so a test that patches that one module's clock drives both.
"""

from __future__ import annotations

from argparse import Namespace
from typing import Any

from . import commands, delivery, pending
from .errors import SendError
from .exit_codes import EXIT_HERDR_ERROR, EXIT_SUCCESS
from .handoff import PaneLock, log
from .runner import HerdrRunner

DELIVERER = "deliverer"


def _record_args(pane_id: str, record: dict[str, Any], interval: float) -> Namespace:
    """The send options the caller saved with the message."""
    return Namespace(
        target=pane_id, tui=record.get("tui_override"), expect_kind=None, external_caller=True,
        disable_working=bool(record.get("disable_working")), raw_fallback=bool(record.get("raw_fallback")),
        interval=interval,
    )


def deliver_one(runner: HerdrRunner, store: pending.PaneStore, record: dict[str, Any], interval: float) -> str:
    """Deliver the oldest waiting record, retrying until it lands or expires; return the event logged."""
    message_id = record["message_id"]
    try:
        target = commands.resolve_for_delivery(runner, _record_args(store.pane_id, record, interval))
    except SendError as e:
        if e.reason == "target_missing":
            for waiting in store.waiting():
                store.kill(waiting["message_id"], "target_gone")
            return f"target_gone {message_id}: {e.message}"
        raise
    sending = delivery.Delivery(target, store, message_id, DELIVERER)
    remaining = record.get("expires_ts", 0.0) - commands.time.time()
    waiter = commands.Waiter(remaining, interval, sending.note_refusal)

    def attempt() -> None:
        # Sweep first, so a claim left by a crashed caller is retired instead of refusing until expiry.
        store.sweep(commands.time.time())
        sending.attempt()

    try:
        waiter.until_ready(attempt)
    except commands.WaitTimeout as e:
        if store.kill(message_id, "expired") is None:
            return f"unsettled {message_id}: no longer waiting at expiry; last refusal {e.last.reason}"
        return f"expired {message_id}: last refusal {e.last.reason}"
    return outcome_event(message_id, sending.outcome or {})


def outcome_event(message_id: str, outcome: dict[str, Any]) -> str:
    """One log line for a settled delivery; a message another sender delivered first is a skip, not a send."""
    if outcome.get("result") == "dead":
        return f"dead {message_id}: {outcome.get('dead_reason')}"
    if outcome.get("result") == "sent" and outcome.get("delivered_by") != DELIVERER:
        return f"skipped {message_id} (delivered by {outcome.get('delivered_by') or 'another sender'})"
    if outcome.get("result") == "unconfirmed":
        return (f"unconfirmed {message_id}: a prompt opened after the send; the text may have been entered there; "
                f"{len(outcome.get('not_sent', ()))} waiting not sent ({delivery.EARLIER_UNCONFIRMED})")
    steer = outcome.get("steer") or {}
    detail = f" ({steer['detail']})" if steer.get("detail") else ""
    return f"{outcome.get('result')} {message_id} steer={steer.get('method')}:{steer.get('result')}{detail}"


def _drain(runner: HerdrRunner, store: pending.PaneStore, interval: float) -> list[str]:
    """Deliver until nothing waits; a herdr failure is logged and retried after a pause."""
    events = []
    while True:
        store.sweep(commands.time.time())
        waiting = store.waiting()
        if not waiting:
            return events
        try:
            event = deliver_one(runner, store, waiting[0], interval)
        except SendError as e:
            message_id = waiting[0]["message_id"]
            event = f"error {message_id}: {e.reason}: {e.message}"
            if e.exit_code == EXIT_HERDR_ERROR:
                commands.time.sleep(interval)
            else:
                # Waiting cannot fix it (a wrong target or no profile), so the message dies and is reported.
                store.kill(message_id, f"failed_{e.reason}")
        log(store.pane_id, event)
        events.append(event)


def run_deliver(args: Namespace, runner: HerdrRunner) -> tuple[dict[str, Any], int]:
    """Run as the pane's only deliverer; exit at once when another holds the lock."""
    store = pending.PaneStore(args.pane)
    lock = PaneLock(store)
    events: list[str] = []
    # Re-check after releasing: a caller that saw the lock held relies on this run to send its message.
    while store.waiting() and lock.acquire():
        try:
            events += _drain(runner, store, args.interval)
        finally:
            lock.release()
    report = {"command": "deliver", "result": "done", "exit_code": EXIT_SUCCESS, "pane_id": store.pane_id,
              "events": events}
    log(store.pane_id, "exit", f"{len(events)} events")
    return report, EXIT_SUCCESS
