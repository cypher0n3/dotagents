"""The decision log's kind for the shared file repair (spec: docs/specs/file-repair.md, Files in Scope)."""

from __future__ import annotations

import re
from typing import Any

from . import file_repair, store
from .cards import card_rulings
from .errors import DecisionLogError

_WRITTEN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def _check(data: Any) -> str | None:
    """Return why data is not a valid decision log, or None when it is."""
    try:
        store.validate(data)
    except DecisionLogError as error:
        return str(error)
    return None


def _extra(data: Any, _text: str) -> list[str]:
    """Derive meta.last_ruling from the highest ruling a card holds."""
    if not isinstance(data, dict):
        return []
    repairs = []
    cards = [card for section in store.SECTIONS for card in data.get(section) or [] if isinstance(card, dict)]
    highest = max((ruling for card in cards for ruling in card_rulings(card)), default=0)
    for card in cards:
        if isinstance(card.get("evidence"), dict):
            card["evidence"] = [card["evidence"]]
            repairs.append(f"read the evidence of ruling card {card.get('letter')} as a one-entry list")
        letter = card.get("letter")
        revisions = card.get("revisions") or []
        what = "ruling card" if card.get("type") == "ruling" else "card"
        for name, entry in [*((f"a revision in {what}", revision) for revision in revisions),
                            ("the current answer in card", card.get("answer"))]:
            if isinstance(entry, dict) and isinstance(entry.get("evidence"), dict):
                entry["evidence"] = [entry["evidence"]]
                repairs.append(f"read the evidence of {name} {letter} as a one-entry list")
    meta = data.get("meta")
    if isinstance(meta, dict) and (not isinstance(meta.get("last_ruling"), int) or meta["last_ruling"] < highest):
        meta["last_ruling"] = highest
        repairs.append(f"set meta.last_ruling to {highest}, the highest ruling a card holds")
    return repairs


KIND = file_repair.Kind(lock=store.locked, write=store.write,
                        schema=store.SCHEMA, check=_check,
                        timestamp_keys=frozenset({"created", "recorded_at", "at", "when", "deadline"}),
                        timestamp_written=lambda value: bool(_WRITTEN.fullmatch(value)), normalise=_extra)
