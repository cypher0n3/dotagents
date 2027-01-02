"""Ruling cards, interim rulings, and the rulings export (spec: docs/specs/decision-log.md)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import option_refs
from .answers import check_evidence_time
from .cards import all_cards, card_rulings, next_letter, reorder, require_open, supersede_cards, timestamp
from .errors import DecisionLogError
from .export import item, sentences


@dataclass
class NewRuling:
    """The caller-supplied fields of a ruling card that `add --type ruling` records."""

    statement: str
    evidence: dict[str, str]
    scope: str | None = None
    tags: list[str] = field(default_factory=list)
    supersedes: list[str] = field(default_factory=list)
    key: str | None = None
    at: str | None = None


def add_ruling(data: dict[str, Any], new: NewRuling, now: datetime) -> dict[str, Any]:
    """Record a ruling card, or report the ruling card that already holds new.key; return the add result."""
    if new.key is not None:
        for _, card in all_cards(data):
            if card["type"] == "ruling" and card["status"] == "answered" and card.get("key") == new.key:
                return {"letter": card["letter"], "created": False}
    check_evidence_time(new.evidence["when"], now)
    letter = next_letter(data)
    supersede_cards(data, new.supersedes, letter, now)
    data["meta"]["last_ruling"] += 1
    card: dict[str, Any] = {"letter": letter, "type": "ruling", "statement": new.statement,
                            "evidence": [dict(new.evidence)], "ruling": data["meta"]["last_ruling"],
                            "status": "answered", "created": new.at or timestamp(now)}
    optional = {"key": new.key, "scope": new.scope, "tags": list(dict.fromkeys(new.tags)) or None}
    card.update({name: value for name, value in optional.items() if value is not None})
    if new.at is not None:
        card.update(historical=True, recorded_at=timestamp(now))
    reorder(card)
    data["open"].append(card)
    return {"letter": letter, "created": True}


@dataclass
class Interim:
    """An interim ruling as given on the command line: the option, why, and who applies it."""

    option: str
    reason: str
    applied_by: str


def interim_card(data: dict[str, Any], letter: str, interim: Interim, now: datetime,
                 notes: list[str]) -> dict[str, Any]:
    """Move an open card with options to interim, recording the option an agent acts on; return the card."""
    card = require_open(data, letter)
    options = card.get("options", [])
    if not options:
        raise DecisionLogError(f"Card {letter} has no options, so an interim ruling cannot pick one")
    found = option_refs.resolve(options, interim.option, "--option", notes)
    if found is None:
        raise option_refs.unknown_option(options, interim.option, "--option")
    card["status"] = "interim"
    card["interim"] = {"option": found, "reason": interim.reason, "applied_by": interim.applied_by,
                       "at": timestamp(now)}
    reorder(card)
    return card


def export_rulings(data: dict[str, Any]) -> str:
    """Return the Markdown section listing every standing ruling in ruling-number order.

    Answered cards and ruling cards are listed together; a superseded ruling card is left out.
    """
    log_id = data["meta"]["id"]
    entries = sorted(((number, card) for _, card in all_cards(data) if card["status"] == "answered"
                      for number in card_rulings(card)[-1:]), key=lambda entry: entry[0])
    if not entries:
        raise DecisionLogError("No rulings in this log")
    lines = ["## Rulings", "", f"The standing rulings of decision log `{log_id}`, in ruling-number order.", ""]
    for number, card in entries:
        lines += [f"### `{log_id}:{number}`", "", *_ruling_lines(card, log_id), ""]
    return "\n".join(lines)


def _ruling_lines(card: dict[str, Any], log_id: str) -> list[str]:
    lines = [f"- Card: `{log_id}:{card['letter']}`, a {card['type']}"]
    if card["type"] != "ruling":
        lines += item("Question", card["question"])
        answer = card["answer"]
        texts = {option["id"]: option["text"] for option in card.get("options", [])}
        if "option" in answer:
            lines += item("Decision", f"{answer['option']}, {texts[answer['option']]}")
        if "note" in answer:
            lines += item("Note", answer["note"])
        return lines
    lines += item("Statement", card["statement"])
    if "scope" in card:
        lines += item("Scope", card["scope"])
    if "tags" in card:
        lines.append(f"- Tags: {', '.join(card['tags'])}")
    for evidence in card["evidence"]:
        quote = sentences(f'"{evidence["quote"]}"')
        lines.append(f"- Evidence, given in {evidence['where']} at {evidence['when']}:")
        lines += [f"  - {quote[0]}", *(f"    {sentence}" for sentence in quote[1:])]
    return lines
