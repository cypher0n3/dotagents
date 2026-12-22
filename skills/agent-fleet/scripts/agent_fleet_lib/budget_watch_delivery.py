"""Watch delivery and retry book (Fleet Budget: Delivery Book, Urgent Push, Log Lines, Dry Run)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from . import alerts, meter, sender
from .budget_watch_recipients import Audience
from .errors import FleetError

SETTLED = ("delivered", "missing")


def match(book: dict, candidate: dict, restop: float) -> str | None:
    """Match distinct drifts across days and other alerts by window/day/line, allowing line jitter."""
    for key, prior in reversed(list(book.items())):
        fields = ("kind", "window", "scope")
        if candidate["kind"] != "WINDOW-DRIFT":
            fields = ("day", *fields)
        if any(prior[field] != candidate[field] for field in fields):
            continue
        left, right = prior["line"], candidate["line"]
        if left == right:
            return key
        if candidate["kind"] in ("STOP", "BREACH", "CARRIED"):
            return key if left is not None and right is not None and abs(left - right) < restop else None
    return None


def install(book: dict, candidate: dict, restop: float) -> tuple[str, dict]:
    """Retain the original message and recipients for retries, even after the condition clears."""
    key = match(book, candidate, restop)
    if key is None:
        key = f"{candidate['day']}:{candidate['kind']}:{len(book) + 1}"
        while key in book:
            key += "-2"
        book[key] = candidate
    elif candidate["kind"] == "WINDOW-DRIFT" and book[key]["day"] != candidate["day"] and book[key]["logged"]:
        # Older watch state can have a delivery book entry without a retained window marker.
        book[key]["complete"] = True
    return key, book[key]


def preview(candidate: dict, book: dict, restop: float) -> dict:
    """Print every decided alert, including those already emitted by a live tick."""
    key = match(book, candidate, restop)
    return {"kind": candidate["kind"], "pool": candidate["pool"], "values": candidate["values"],
            "text": candidate["text"], "recipients": candidate["recipients"],
            "already_sent": key is not None and book[key]["logged"]}


class Delivery:
    """Use the daemon sender and operator inbox; retain a failed push as another book recipient."""

    def __init__(self, audience: Audience, gate: sender.Gate, role: dict, now: datetime,
                 *, env: Mapping[str, str], log: Callable[[str], None]) -> None:
        self.audience = audience
        self.gate = gate
        self.role = role
        self.now = now
        self.env = env
        self.log = log

    def send(self, key: str, entry: dict) -> None:
        """Deliver only unsettled recipients; a completed STOP is the durable stop marker."""
        if not entry["logged"]:
            self.log(entry["text"].splitlines()[0])
            entry["logged"] = True
        if entry["complete"]:
            return
        urgent = entry["kind"] == "BREACH" and bool(self.role.get("urgent_push"))
        for recipient in entry["recipients"]:
            if entry["outcomes"].get(recipient) not in SETTLED:
                self._outcome(entry, recipient, self._prompt(recipient, entry))
        if urgent and entry["outcomes"].get("operator") not in SETTLED:
            self._outcome(entry, "operator", self._push(entry["text"]))
        if entry["kind"] in ("BREACH", "AMOUNT-STOP"):
            self._inbox(key, entry)
        entry["complete"] = all(outcome in SETTLED for outcome in entry["outcomes"].values())

    def _inbox(self, key: str, entry: dict) -> None:
        if entry["inbox"]:
            return
        inbox = self.role.get("operator_inbox")
        if not inbox:
            raise FleetError("budget alert needs quartermaster.operator_inbox (or admiral.operator_inbox)")
        digest = hashlib.sha256(f"{entry['pool']}:{key}".encode()).hexdigest()[:24]
        alert_key = f"budget:{entry['kind']}:{digest}"
        directory = Path(inbox).expanduser()
        if alerts.open_alert(directory, alert_key) is None:
            alerts.write_alert(directory, alert_key, self.now.timestamp(), entry["text"] + "\n", self.env)
        entry["inbox"] = True

    def _prompt(self, name: str, entry: dict) -> str:
        live = next((seat for seat in self.audience.live if seat.name.casefold() == name.casefold()), None)
        if live is None:
            return "missing"
        worker = name in entry.get("workers", ())
        text = entry["worker_text"] if worker else entry["text"]
        if name == self.audience.holder:
            text += f"\nRecipients and outcomes: {entry['outcomes']}"
        try:
            result = self.gate.prompt(name, text, self.audience.profiles.get(live.pane, {}))
        except (OSError, FleetError) as error:
            return f"error: {error}"
        if result.outcome == sender.DELIVERED:
            return "delivered"
        if result.outcome == sender.CAPTAIN_MISSING or (result.code == 13 and result.outcome == sender.SKIP):
            return "missing"
        return "blocked" if result.code in (10, 11, 12, 20) else f"error-{result.code}"

    def _push(self, text: str) -> str:
        try:
            code, _, _ = sender.proc_runner([*self.role["urgent_push"], text], self.env, timeout=30)
        except OSError as error:
            return f"error: {error}"
        return "delivered" if not code else f"error-{code}"

    def _outcome(self, entry: dict, recipient: str, outcome: str) -> None:
        if entry["outcomes"].get(recipient) != outcome:
            self.log(f"DELIVERY {entry['pool']} {entry['kind']} {recipient} {outcome}")
        entry["outcomes"][recipient] = outcome


def sample(reading: meter.Reading, window: str) -> dict:
    """Keep the last tick's sample even when METER did not change."""
    return {"used": reading.used, "read_at": meter.fmt(reading.read_at), "window": window}
