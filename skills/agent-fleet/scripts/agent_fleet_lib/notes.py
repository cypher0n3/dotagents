"""Agent notes to the operator: the notify.notes settings with their defaults, the checks on a note,
whether a note is shown now, and the notes read back from their cards and NOTIFY lines.

Spec: Desktop Notifications, Agent Notes (R-FLEET-162 through R-FLEET-171).
"""

from __future__ import annotations

import copy
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .wakefile import one_line, stamp
from .yamlio import load_mapping, plain

LEVELS = ("urgent", "fyi")
HTTPS = "https://"
CONTROL = ("Cc", "Zl", "Zp")
LINK_MAX = 1000
# Fits the longest body_max, a coder's captain line, the held line, and the longest link, so no note is cut.
NOTE_BODY_CAP = 1600
QUIET = "quiet hours"
RATE = "rate limit"
HELD_OUTCOMES = (f"skipped: {QUIET}", f"skipped: {RATE}")
KEY_PREFIX = "note"
SLUG_OUTSIDE = re.compile(r"[^A-Za-z0-9_.-]+")
DAY_SECONDS = 24 * 3600
LEVEL_LABEL = "Level: "
LINK_LABEL = "Link: "
CAPTAIN_LABEL = "Captain: "
DEFAULTS: dict = {
    "title_max": 60,
    "body_max": 300,
    "urgent": {"per_sender_seconds": 900, "quiet_hours": "send"},
    "fyi": {"per_fleet_seconds": 3600, "quiet_hours": "hold"},
}


def settings(policy: dict) -> dict:
    """Return the policy's notify.notes with every absent key at its default."""
    given = (policy.get("notify") or {}).get("notes") or {}
    merged = copy.deepcopy(DEFAULTS)
    for key, value in given.items():
        if key in LEVELS:
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


class NoteError(ValueError):
    """A note the tool refuses, worded as a usage error that names the limit that was broken."""


@dataclass(frozen=True)
class Content:
    """A checked note: the one-line title, the body with its line breaks, and the link as a URL or ''."""

    title: str
    body: str
    link: str


def content(title: str, body: str, link: str, limits: dict) -> Content:
    """Return the note as shown, or raise NoteError; a note is never truncated (R-FLEET-167)."""
    clean_title = one_line_title(title)
    cleaned = clean_body(body.strip())
    _check_length("--title", clean_title, limits["title_max"], "title_max")
    _check_length("--body", cleaned, limits["body_max"], "body_max")
    return Content(clean_title, cleaned, link_url(link) if link else "")


def one_line_title(text: str) -> str:
    """Return text with each control character and line or paragraph separator replaced by a space, so the card
    and the notification show the same one line."""
    return "".join(" " if unicodedata.category(char) in CONTROL else char for char in text).strip()


def clean_body(text: str) -> str:
    """Return text with its line feeds kept and every other control character removed."""
    return "".join(char for char in text
                   if char == "\n" or unicodedata.category(char) not in CONTROL)


def _check_length(switch: str, text: str, limit: int, key: str) -> None:
    if not text:
        raise NoteError(f"argument {switch}: is empty")
    if len(text) > limit:
        raise NoteError(f"argument {switch}: has {len(text)} characters; the limit is {limit} "
                        f"(notify.notes.{key})")


def link_url(link: str) -> str:
    """Return an https:// URL as one line, or an existing local path as its absolute file:// URL; at most LINK_MAX."""
    url = _url(link)
    if len(url) > LINK_MAX:
        raise NoteError(f"argument --link: has {len(url)} characters; the limit is {LINK_MAX}")
    return url


def _url(link: str) -> str:
    if link.startswith(HTTPS) and len(link) > len(HTTPS):
        return one_line(link)
    path = Path(link).expanduser()
    if link.strip() and path.exists():
        return path.resolve().as_uri()
    raise NoteError(f"argument --link: {one_line(link)!r} is neither an existing local path nor an https:// URL")


def shown_body(body: str, captain_line: str, held: str, link: str) -> str:
    """Return the notification body: the note's body, a coder's captain line, the held line, then the link last."""
    return "\n".join(part for part in (body, captain_line, held, link) if part)


@dataclass(frozen=True)
class Past:
    """An earlier note of the fleet: when, its level and sender, whether it was shown, and whether it was held."""

    at: float
    level: str
    sender: str
    shown: bool
    held: bool = False


@dataclass(frozen=True)
class Gate:
    """Whether a note may be shown now; when not, why, and whether it is held rather than dropped."""

    show: bool
    reason: str = ""
    held: bool = False


def gate(level: str, sender: str, now: float, *, quiet: bool, history: list[Past], limits: dict) -> Gate:
    """Return whether the note passes its level's quiet-hours rule and rate limit (R-FLEET-165, R-FLEET-166)."""
    rule = limits[level]
    if quiet and rule["quiet_hours"] != "send":
        return Gate(False, QUIET, held=rule["quiet_hours"] == "hold")
    if level == "urgent":
        interval = rule["per_sender_seconds"]
        same = [past for past in history if past.level == level and past.sender.casefold() == sender.casefold()]
    else:
        interval = rule["per_fleet_seconds"]
        same = [past for past in history if past.level == level]
    if interval and any(past.shown and now - past.at < interval for past in same):
        return Gate(False, RATE, held=True)
    return Gate(True)


def local_clock(moment: float) -> str:
    """Return the local HH:MM of a moment."""
    return time.strftime("%H:%M", time.localtime(moment))


def held_line(history: list[Past], clock: Callable[[float], str] = local_clock) -> str:
    """Return the line a shown note adds for the notes held since the last one shown, or ''."""
    shown = [past.at for past in history if past.shown]
    after = max(shown) if shown else float("-inf")
    held = sorted(past.at for past in history if past.held and past.at >= after)
    if not held:
        return ""
    return f"+{len(held)} more since {clock(max(shown) if shown else held[0])}; see the decision log"


def note_key(fleet: str, sender: str, now: float) -> str:
    """Return a note card's key: note:<fleet>:<sender slug>:<UTC send time>; it holds no space, so a NOTIFY line
    splits after it."""
    return f"{KEY_PREFIX}:{fleet}:{sender_slug(sender)}:{stamp(now)}"


def sender_slug(sender: str) -> str:
    """Return the sender's name with each run of characters outside [A-Za-z0-9_.-] replaced by '-'."""
    return SLUG_OUTSIDE.sub("-", sender).strip("-")


def card_context(body: str, level: str, link: str, captain_line: str) -> str:
    """Return the card's context: the body, a blank line, then the level, the link, and a coder's captain line."""
    lines = [f"{LEVEL_LABEL}{level}", *([f"{LINK_LABEL}{link}"] if link else []),
             *([captain_line] if captain_line else [])]
    return body + "\n\n" + "\n".join(lines)


@dataclass(frozen=True)
class Recorded:
    """A note read back from its card, with the outcome of its last NOTIFY line.

    at is the card's created time and outcome_at the time of its last NOTIFY line, both this host's clock; the
    stamp in the key is only part of the key (Desktop Notifications, Levels).
    """

    key: str
    at: float
    level: str
    sender: str
    title: str
    body: str
    link: str
    captain_line: str
    outcome: str
    outcome_at: float = float("-inf")

    def past(self) -> Past:
        """Return the note for the gate: a shown or held note counts from when that was recorded, any other from
        its card."""
        shown, held = self.outcome == "sent", self.outcome in HELD_OUTCOMES
        return Past(at=self.outcome_at if shown or held else self.at, level=self.level, sender=self.sender,
                    shown=shown, held=held)


def read_card(card: dict, fleet: str, outcome_of: dict[str, str],
              outcome_at: dict[str, float] | None = None) -> Recorded | None:
    """Return the note a card holds, or None for a card that is not one of this fleet's notes, such as a damaged
    one whose key has no send stamp, whose created is no timestamp, or whose level is unknown, so it never stops a
    send or a daemon tick."""
    key = str(card.get("key") or "")
    if not key.startswith(f"{KEY_PREFIX}:{fleet}:") or not _stamped(key):
        return None
    at = _time(str(card.get("created") or ""), "%Y-%m-%dT%H:%M:%SZ")
    if at is None:
        return None
    body, _, tail = str(card.get("context") or "").rpartition("\n\n")
    lines = tail.splitlines()

    def field(label: str) -> str:
        return next((line.removeprefix(label) for line in lines if line.startswith(label)), "")

    captain = field(CAPTAIN_LABEL) or field("Lead: ")
    if field(LEVEL_LABEL) not in LEVELS:
        return None
    return Recorded(key=key, at=at, level=field(LEVEL_LABEL), sender=str(card.get("requester") or ""),
                    title=str(card.get("question") or ""), body=body, link=field(LINK_LABEL),
                    captain_line=f"{CAPTAIN_LABEL}{captain}" if captain else "", outcome=outcome_of.get(key, ""),
                    outcome_at=(outcome_at or {}).get(key, float("-inf")))


def _stamped(key: str) -> bool:
    """Return whether a note's key ends with a send stamp; the stamp is never read as a time."""
    return _time(key.rpartition(":")[2], "%Y%m%dT%H%M%S%fZ") is not None


def _time(text: str, form: str) -> float | None:
    try:
        return datetime.strptime(text, form).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def outcomes(lines: list[str]) -> dict[str, str]:
    """Return each note's last NOTIFY outcome from event-log lines `<time> NOTIFY <key> <outcome>`."""
    result: dict[str, str] = {}
    for line in lines:
        text = line.partition(" ")[2]
        if text.startswith(f"NOTIFY {KEY_PREFIX}:"):
            key, _, outcome = text.removeprefix("NOTIFY ").partition(" ")
            result[key] = outcome
    return result


def outcome_times(lines: list[str]) -> dict[str, float]:
    """Return when this host recorded each note's last NOTIFY line, such as when it showed or held the note."""
    result: dict[str, float] = {}
    for line in lines:
        text = line.partition(" ")[2]
        if text.startswith(f"NOTIFY {KEY_PREFIX}:"):
            result[text.removeprefix("NOTIFY ").partition(" ")[0]] = _line_time(line)
    return result


def counts(lines: list[str], now: float) -> dict[str, int]:
    """Return how many notes were sent and held in the 24 hours before now, by each note's last NOTIFY line then."""
    recent = [line for line in lines if now - _line_time(line) < DAY_SECONDS]
    last = outcomes(recent).values()
    return {"sent": sum(outcome == "sent" for outcome in last),
            "held": sum(outcome in HELD_OUTCOMES for outcome in last)}


def _line_time(line: str) -> float:
    """Return the moment an event-log line starts with; a line without one, such as an old hand-written line, is
    as old as can be, so it is never counted."""
    moment = _time(line.partition(" ")[0], "%Y-%m-%dT%H:%M:%SZ")
    return float("-inf") if moment is None else moment


def log_cards(path: Path) -> list[dict]:
    """Return every card of a decision log, open and archived; none when the log does not exist yet."""
    if not path.is_file():
        return []
    data = plain(load_mapping(path))
    return [card for section in ("open", "answered") for card in data.get(section) or [] if isinstance(card, dict)]
