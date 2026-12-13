"""Operator grants for notional work: key parsing, matching, and GRANT-START baselines (spec: Budget Allowance Policy).

Decision-log card content is untrusted text, so every field is checked before it counts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .meter import event_text, number, parse_stamp

PREFIX = "notional-grant"
EXPIRY = "%Y%m%dT%H%MZ"
APPROVE = "approve"
AMOUNT = re.compile(r"[1-9]\d{0,2}")


@dataclass(frozen=True)
class Grant:
    """One accepted grant: an answered card whose key and ruling check out."""

    key: str
    pool: str
    amount: int
    expiry: datetime
    models: tuple[str, ...]
    ruling: str
    answered_at: datetime


def parse_key(key: object, pool: str) -> tuple[int, datetime, tuple[str, ...]] | None:
    """Return amount, expiry, and models from a grant key for pool, or None when it is malformed or another pool's.

    The key splits on ':' into at most five segments, so a model name with a colon stays whole in the last one,
    and the second segment must equal the pool name exactly.
    """
    if not isinstance(key, str) or not _word(key):
        return None
    parts = key.split(":", 4)
    if len(parts) < 4 or parts[0] != PREFIX or parts[1] != pool or not AMOUNT.fullmatch(parts[2]):
        return None
    amount = int(parts[2])
    try:
        expiry = datetime.strptime(parts[3], EXPIRY).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    models: tuple[str, ...] = ()
    if len(parts) == 5:
        models = tuple(model for model in parts[4].split(",") if model)
        if not models:
            return None
    if amount > 100:
        return None
    return amount, expiry, models


def _ruling(card: dict, log_id: object) -> str | None:
    """Return the card's ruling cited as <log-id>:<number> when its answer carries the evidence, else None."""
    answer = card.get("answer")
    if not isinstance(answer, dict) or not isinstance(log_id, str) or not log_id:
        return None
    ruling, evidence = answer.get("ruling"), answer.get("evidence")
    if isinstance(ruling, bool) or not isinstance(ruling, int) or ruling < 1 or not isinstance(evidence, dict):
        return None
    if not all(isinstance(evidence.get(name), str) and evidence[name] for name in ("quote", "where", "when")):
        return None
    return f"{log_id}:{ruling}"


def approved(card: dict) -> bool:
    """Return whether the answer chose the card's one option whose text is `approve`; anything else is no grant."""
    options = card.get("options")
    answer = card.get("answer")
    if not isinstance(options, list) or not isinstance(answer, dict):
        return False
    ids = [option.get("id") for option in options
           if isinstance(option, dict) and str(option.get("text", "")).strip().lower() == APPROVE]
    return len(ids) == 1 and isinstance(ids[0], str) and bool(ids[0]) and answer.get("option") == ids[0]


def _answered_at(card: dict) -> datetime | None:
    try:
        return parse_stamp(str(card["answer"]["at"]))
    except (KeyError, TypeError, ValueError):
        return None


def accept(card: object, log_id: object, pool: str, now: datetime) -> Grant | None:
    """Return the grant a decision card makes for pool, or None unless it is an answered, unexpired, ruled decision."""
    if not isinstance(card, dict) or card.get("type") != "decision" or card.get("status") != "answered":
        return None
    if not approved(card):
        return None
    parsed = parse_key(card.get("key"), pool)
    ruling = _ruling(card, log_id)
    answered_at = _answered_at(card)
    if parsed is None or ruling is None or answered_at is None or parsed[1] <= now:
        return None
    return Grant(key=card["key"], pool=pool, amount=parsed[0], expiry=parsed[1], models=parsed[2], ruling=ruling,
                 answered_at=answered_at)


def find_grant(cards: list[tuple[object, object]], pool: str, now: datetime) -> Grant | None:
    """Return the first accepted grant among (card, log id) pairs, or None."""
    for card, log_id in cards:
        grant = accept(card, log_id, pool, now)
        if grant is not None:
            return grant
    return None


def grant_start_text(grant: Grant, read_at: datetime, used: float) -> str:
    """Return the GRANT-START event text written the first time a grant is used."""
    return f"GRANT-START {grant.pool} {grant.key} {read_at.strftime('%Y-%m-%dT%H:%M:%SZ')} used={number(used)}"


def _word(text: str) -> bool:
    return bool(text) and text.isprintable() and not any(char.isspace() for char in text)


def notional_start_text(pool: str, facts: tuple[str, str, str, str], read_at: datetime, used: float) -> str:
    """Return the NOTIONAL-START event text for a cloud seat the gate allows, with the declared seat facts.

    facts is (seat name, kind, model, effort); each must be one word, so the line stays parseable.
    """
    if not all(_word(fact) for fact in facts):
        raise ValueError("seat name, kind, model, and effort must each be one word of printable characters")
    return f"NOTIONAL-START {pool} {' '.join(facts)} {read_at.strftime('%Y-%m-%dT%H:%M:%SZ')} used={number(used)}"


def baseline(entries: list[str], grant: Grant) -> float | None:
    """Return the used value of the grant's GRANT-START line, or None when there is none or it is malformed."""
    for text in map(event_text, entries):
        words = text.split(" ")
        if len(words) == 5 and words[:3] == ["GRANT-START", grant.pool, grant.key] and words[4].startswith("used="):
            try:
                return float(words[4][len("used="):])
            except ValueError:
                return None
    return None


def rotated_out(log_started: datetime | None, grant: Grant) -> bool:
    """Return whether the log was rotated after the grant was answered, so its GRANT-START may have gone.

    log_started is the stamp of the current log's first line when a rotation backup exists, else None.
    """
    return log_started is not None and log_started > grant.answered_at
