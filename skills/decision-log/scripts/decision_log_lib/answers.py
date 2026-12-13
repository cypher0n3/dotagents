"""Answering cards: evidence, ruling numbers, and answer revisions that keep their history."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .cards import TIMESTAMP_FORMAT, reorder, require, timestamp
from .errors import ArgumentError, DecisionLogError

# Clock skew allowed between the operator's words and this machine; later evidence is refused.
EVIDENCE_SKEW = timedelta(minutes=5)


@dataclass
class Answer:
    """One answer as given on the command line, with its evidence and recorder."""

    evidence: dict[str, str]
    recorded_by: dict[str, str]
    option: str | None = None
    note: str | None = None
    by: str | None = None
    record: str | None = None
    operator: bool = False
    revise: bool = False


def answer_card(data: dict[str, Any], letter: str, answer: Answer, now: datetime) -> dict[str, Any]:
    """Record an answer and return the card; a revision keeps the previous answer in the card's revisions.

    A decision's answer is always an operator ruling and takes the next ruling number; a question's answer takes
    one only when answer.operator says the evidence quotes the operator.
    """
    _, card = require(data, letter)
    _check_state(card, letter, answer.revise)
    _check_choice(card, letter, answer)
    _check_evidence_time(answer.evidence["when"], now)
    recorded: dict[str, Any] = {name: value for name, value in
                                (("option", answer.option), ("note", answer.note), ("by", answer.by))
                                if value is not None}
    if card["type"] == "decision" or answer.operator:
        data["meta"]["last_ruling"] += 1
        recorded["ruling"] = data["meta"]["last_ruling"]
    if answer.record is not None:
        recorded["record"] = answer.record
    recorded["evidence"] = dict(answer.evidence)
    recorded["recorded_by"] = dict(answer.recorded_by)
    recorded["at"] = timestamp(now)
    if answer.revise:
        card["revisions"] = [*card.get("revisions", []), card["answer"]]
    card["status"] = "answered"
    card["answer"] = recorded
    reorder(card)
    return card


def _check_evidence_time(when: str, now: datetime) -> None:
    """Refuse an evidence time that is not a UTC timestamp or is more than EVIDENCE_SKEW after now."""
    try:
        given = datetime.strptime(when, TIMESTAMP_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError as e:
        raise ArgumentError(f"Invalid --evidence-when {when!r}: use YYYY-MM-DDTHH:MM:SSZ") from e
    if given > now + EVIDENCE_SKEW:
        raise ArgumentError(f"Invalid --evidence-when {when!r}: it is more than 5 minutes in the future")


def _check_state(card: dict[str, Any], letter: str, revise: bool) -> None:
    if revise and card["status"] != "answered":
        raise DecisionLogError(f"Card {letter} is {card['status']}; --revise needs an answered card")
    if not revise and card["status"] == "answered":
        raise DecisionLogError(f"Card {letter} is already answered; pass --revise to record a new answer")
    if not revise and card["status"] != "open":
        raise DecisionLogError(f"Card {letter} is {card['status']}, not open")


def _check_choice(card: dict[str, Any], letter: str, answer: Answer) -> None:
    if answer.option is None and answer.note is None:
        raise ArgumentError("An answer needs --option or --note")
    if answer.option is not None and answer.option not in {item["id"] for item in card.get("options", [])}:
        raise DecisionLogError(f"Card {letter} has no option {answer.option}")
