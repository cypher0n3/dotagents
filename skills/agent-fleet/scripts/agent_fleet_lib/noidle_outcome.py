"""A captain's visible outcomes after a review wake, read live and never from the captain's claim (R-FLEET-048)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from . import board
from .errors import FleetError
from .noidle_log import parse_time
from .yamlio import load_mapping, plain

NOTIONAL_TAG = "notional"
BLOCKED_PREFIX = "blocked: need direction"


def board_digest(tasks: list[dict]) -> str:
    """Return a digest of the board's task ids, statuses, and assignees; a dispatch changes it."""
    rows = sorted((str(task.get("id", "")), board.status(task), board.assignee_name(task)) for task in tasks)
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()


def _created(value: object) -> float | None:
    """Return a created timestamp as POSIX time; the YAML reader may already have parsed it."""
    if isinstance(value, datetime):
        return value.timestamp()
    return parse_time(str(value)) if value else None


def _after(value: object, since: float) -> bool:
    created = _created(value)
    return created is not None and created >= int(since)


def notional_since(tasks: list[dict], since: float) -> bool:
    """Return whether a board task tagged notional was created at or after since."""
    return any(NOTIONAL_TAG in board.tags_of(task)[0] and _after(task.get("created"), since) for task in tasks)


def fleet_cards(path: Path) -> list[dict]:
    """Return the cards of a fleet decision log, or none when the log does not exist yet."""
    if not path.is_file():
        return []
    cards = plain(load_mapping(path).get("open") or [])
    if not isinstance(cards, list):
        raise FleetError(f"decision log unreadable: open in {path} must be a list")
    return [card for card in cards if isinstance(card, dict)]


def blocked_card_since(cards: list[dict], captain: str, since: float) -> bool:
    """Return whether the captain opened a blocked: need direction card at or after since."""
    return any(str(card.get("question", "")).startswith(BLOCKED_PREFIX)
               and str(card.get("requester") or "").casefold() == captain.casefold()
               and _after(card.get("created"), since) for card in cards)


def captain_outcome(check: dict, tasks: list[dict], cards: list[dict], captain: str, working: int) -> str:
    """Return the first visible outcome for an open check, or an empty string for none.

    Work in motion counts only for running-review: a backlog-review wake had no actionable work.
    """
    if board_digest(tasks) != check["digest"]:
        return "board"
    if notional_since(tasks, check["wake"]):
        return "notional"
    if blocked_card_since(cards, captain, check["wake"]):
        return "blocked-card"
    if check["reason"] == "running-review" and working:
        return "motion"
    return ""
