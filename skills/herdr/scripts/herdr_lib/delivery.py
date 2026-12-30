"""Saved-message delivery: send the oldest waiting message, check once after the send, and settle an unconfirmed one.

The one-step send and the post-send check are specified in references/safe-send.md, After the Send.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from . import pending
from .errors import SendError
from .exit_codes import EXIT_BUSY
from .steer import Steerer

if TYPE_CHECKING:
    from .commands import Target

# Internal: a send just happened, so check again at once instead of backing off.
RECHECK = "recheck"
# The dead_reason of a message sent into a pane that was blocked right after the send.
UNCONFIRMED = "unconfirmed_blocked"
# The dead_reason of a message that was not sent because an earlier message to the pane is unconfirmed.
EARLIER_UNCONFIRMED = "not_sent_earlier_unconfirmed"

UNCONFIRMED_NEXT_STEP = (
    "Delivery is unconfirmed: a prompt opened right after the send, so the message may not have arrived, and its "
    "text may have been entered in that prompt (it can be a password or key prompt or a form). It was not resent "
    "and no key was sent after it. Read the pane; answer the prompt only with the user's approval, and resend only "
    "if the message is still needed."
)

EARLIER_NEXT_STEP = (
    "An earlier saved message to this pane is the unconfirmed one (unconfirmed_message_id); your message was not "
    "sent and was moved to dead/, so nothing else goes to the pane. "
)


def refusal_block(error: SendError | None) -> dict[str, Any] | None:
    """Return the last_refusal block of a report."""
    if error is None:
        return None
    return {"code": error.exit_code, "reason": error.reason, "detail": error.message}


class Delivery:
    """Deliver a target's saved messages oldest first, ending with this caller's own."""

    def __init__(self, target: Target, store: pending.PaneStore, own_id: str, sender: str | None):
        self.target = target
        self.store = store
        self.own_id = own_id
        self.sender = sender
        self.delivered_first: list[str] = []
        self.outcome: dict[str, Any] | None = None

    def _settled_elsewhere(self) -> dict[str, Any] | None:
        """Return the final state of this caller's message if another sender settled it."""
        if any(r["message_id"] == self.own_id for r in self.store.waiting()):
            return None
        sent = self.store.sent(self.own_id)
        if sent is not None:
            return {"result": "sent", "delivered_by": sent.get("delivered_by")}
        dead = self.store.dead(self.own_id)
        if dead is not None and dead.get("dead_reason") == UNCONFIRMED:
            return {"result": "unconfirmed", "dead_reason": UNCONFIRMED, "may_have_been_entered": True,
                    "unconfirmed_message_id": self.own_id}
        if dead is not None:
            return {"result": "dead", "dead_reason": dead.get("dead_reason")}
        return None

    def attempt(self) -> None:
        """Check the target, then send the oldest waiting message; succeed once this caller's is sent."""
        self.outcome = self._settled_elsewhere()
        if self.outcome is not None:
            return
        self.target.check_ready()
        waiting = self.store.waiting()
        if not waiting:
            raise SendError(EXIT_BUSY, "Another caller is sending this message now", "claimed_elsewhere")
        record = self.store.claim(waiting[0]["message_id"], self.sender)
        if record is None:
            raise SendError(EXIT_BUSY, "Another caller claimed the next message first", RECHECK)
        try:
            self.target.runner.send(self.target.send_argv(record["text"], record.get("tui")))
        except SendError:
            # herdr may have typed the text before failing, so a resend could deliver it twice.
            self.store.kill(record["message_id"], "send_failed", ".sending")
            raise
        # One re-read after the one-step send; a prompt now open means the text may not have arrived.
        screen = self.target.blocked_after_send()
        if screen is not None:
            self._settle_unconfirmed(record, screen)
            return
        self.store.mark_sent(record["message_id"], self.sender)
        steer = Steerer(self.target.runner, self.target.pane_id, time.sleep).after_send(
            record["text"], record.get("tui") or self.target.tui, self.target.observed.get("agent_status"),
            self.target.screen_before)
        if record["message_id"] != self.own_id:
            self.delivered_first.append(record["message_id"])
            raise SendError(EXIT_BUSY, "Delivered an older saved message first", RECHECK)
        self.outcome = {"result": "sent", "delivered_by": self.sender, "steer": steer}

    def _settle_unconfirmed(self, record: dict[str, Any], screen: str) -> None:
        """Retire a message sent into a blocked pane: never resent, never sent, no more keys."""
        message_id = record["message_id"]
        self.store.kill(message_id, UNCONFIRMED, ".sending")
        # Nothing else goes to a pane with a prompt open: every waiting message, this caller's own included, dies.
        not_sent = [w["message_id"] for w in self.store.waiting()
                    if self.store.kill(w["message_id"], EARLIER_UNCONFIRMED) is not None]
        reason = EARLIER_UNCONFIRMED if message_id != self.own_id else UNCONFIRMED
        self.outcome = {"result": "unconfirmed", "dead_reason": reason, "screen": screen,
                        "may_have_been_entered": True, "unconfirmed_message_id": message_id,
                        "not_sent": not_sent}

    def note_refusal(self, error: SendError, attempts: int) -> None:
        """Record the latest refusal on the saved message."""
        self.store.update(
            self.own_id,
            attempts=attempts,
            last_refusal=refusal_block(error),
            status_at_refusal=dict(self.target.observed),
        )


def unconfirmed_fields(outcome: dict[str, Any]) -> dict[str, Any]:
    """The report fields of an unconfirmed outcome."""
    earlier = outcome.get("dead_reason") == EARLIER_UNCONFIRMED
    return {
        "result": "unconfirmed",
        "may_have_been_entered": True,
        "blocked_screen": outcome.get("screen"),
        "unconfirmed_message_id": outcome.get("unconfirmed_message_id"),
        "sent": False,
        "not_sent_count": len(outcome.get("not_sent", ())),
        "next_step": (EARLIER_NEXT_STEP if earlier else "") + UNCONFIRMED_NEXT_STEP,
    }
