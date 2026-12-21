"""Grants for notional work: record scopes and baselines (Fleet Budget: Notional Work Gate Changes, Cost Hints)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from . import noidle_log
from .meter import event_text, fmt, number, parse_stamp


@dataclass(frozen=True)
class Grant:
    """One active grant record."""

    id: str
    pool: str
    amount: float
    expiry: datetime
    models: tuple[str, ...]
    granted_at: datetime


def find_grant(entries: list[dict]) -> Grant | None:
    """Return the oldest of the active matching records selected by the gate, or None."""
    if not entries:
        return None
    entry = min(entries, key=lambda row: parse_stamp(row["set_at"]))
    return Grant(entry["id"], entry["pool"], entry["value"], parse_stamp(entry["until"]),
                 tuple(entry["scope"].get("model", [])), parse_stamp(entry["set_at"]))


def grant_start_text(grant: Grant, read_at: datetime, used: float) -> str:
    """Return the GRANT-START event text written the first time a grant is used."""
    return f"GRANT-START {grant.pool} {grant.id} {fmt(read_at)} used={number(used)}"


def is_word(text: str) -> bool:
    """Return whether text is one word of printable characters, so an event line stays parseable."""
    return bool(text) and text.isprintable() and not any(char.isspace() for char in text)


def notional_start_text(pool: str, facts: tuple[str, str, str, str], read_at: datetime, used: float) -> str:
    """Return the NOTIONAL-START event text for a cloud seat the gate allows, with the declared seat facts.

    facts is (seat name, kind, model, effort); each must be one word, so the line stays parseable.
    """
    if not all(is_word(fact) for fact in facts):
        raise ValueError("seat name, kind, model, and effort must each be one word of printable characters")
    return f"NOTIONAL-START {pool} {' '.join(facts)} {fmt(read_at)} used={number(used)}"


def baseline(entries: list[str], grant: Grant) -> float | None:
    """Return the used value of the grant's GRANT-START line, or None when there is none or it is malformed."""
    for text in map(event_text, entries):
        words = noidle_log.strip_carried(text).split(" ")
        if len(words) == 5 and words[:3] == ["GRANT-START", grant.pool, grant.id] and words[4].startswith("used="):
            try:
                return float(words[4][len("used="):])
            except ValueError:
                return None
    return None


def rotated_out(log_started: datetime | None, grant: Grant) -> bool:
    """Return whether the log was rotated after the grant was made, so its GRANT-START may have gone.

    log_started is the stamp of the current log's first line when a rotation backup exists, else None.
    """
    return log_started is not None and log_started > grant.granted_at
