"""Answering cards: evidence, ruling numbers, and answer revisions that keep their history."""

from __future__ import annotations

import shlex
import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from . import option_refs
from .cards import TIMESTAMP_FORMAT, UNRESOLVED, reorder, require, timestamp
from .errors import ArgumentError, DecisionLogError

# Clock skew allowed between the operator's words and this machine; later evidence is refused.
EVIDENCE_SKEW = timedelta(minutes=5)


@dataclass
class Answer:
    """One answer as given on the command line, with its evidence and recorder."""

    evidence: dict[str, str]
    recorded_by: dict[str, str]
    option: str | None = None
    option_text: str | None = None
    note: str | None = None
    by: str | None = None
    record: str | None = None
    operator: bool = False
    revise: bool = False
    append: bool = False


def answer_card(data: dict[str, Any], letter: str, answer: Answer, now: datetime,
                notes: list[str]) -> dict[str, Any]:
    """Record an answer and return the card; a revision keeps the previous answer in the card's revisions.

    A decision's answer is always an operator ruling and takes the next ruling number; a question's answer takes
    one only when answer.operator says the evidence quotes the operator.
    """
    _, card = require(data, letter)
    if card["type"] == "ruling":
        return _answer_ruling_card(card, letter, answer, now)
    _check_state(card, letter, answer.revise)
    check_evidence_time(answer.evidence["when"], now)
    if answer.append:
        return _append_to_answer(card, answer, now)
    if answer.option is None and answer.note is None and answer.option_text is None:
        raise ArgumentError("An answer needs --option or --note")
    option = _answer_option(card, answer, now, notes)
    recorded: dict[str, Any] = {name: value for name, value in
                                (("option", option), ("note", answer.note), ("by", answer.by))
                                if value is not None}
    if card["type"] == "decision" or answer.operator:
        data["meta"]["last_ruling"] += 1
        recorded["ruling"] = data["meta"]["last_ruling"]
    if answer.record is not None:
        recorded["record"] = answer.record
    recorded["evidence"] = [dict(answer.evidence)]
    recorded["recorded_by"] = dict(answer.recorded_by)
    recorded["at"] = timestamp(now)
    if card["status"] == "interim":
        recorded["interim_result"] = "confirmed" if option == card["interim"]["option"] else "overturned"
    if answer.revise:
        card["revisions"] = [*card.get("revisions", []), card["answer"]]
    card["status"] = "answered"
    card["answer"] = recorded
    reorder(card)
    return card


def _answer_ruling_card(card: dict[str, Any], letter: str, answer: Answer, now: datetime) -> dict[str, Any]:
    """Add the operator's follow-up to a ruling card, the only answer a ruling card takes; refuse any other."""
    if not answer.append:
        raise DecisionLogError(f"Card {letter} is a ruling; use answer {letter} --append TEXT to add the "
                               "operator's follow-up.")
    if card["status"] != "answered":
        raise DecisionLogError(f"Card {letter} is {card['status']}, not answered")
    given = [flag for flag, value in (("--option", answer.option), ("--by", answer.by),
                                      ("--record", answer.record)) if value is not None]
    if given:
        raise ArgumentError(f"argument {given[0]}: a ruling card takes only --append TEXT, "
                            "--evidence-where, and --evidence-when")
    check_evidence_time(answer.evidence["when"], now)
    card["revisions"] = [*card.get("revisions", []),
                         {"statement": card["statement"], "evidence": card["evidence"], "ruling": card["ruling"],
                          "recorded_by": dict(answer.recorded_by), "at": timestamp(now)}]
    card["statement"] = f"{card['statement']}\n{answer.note}"
    card["evidence"] = [*card["evidence"], dict(answer.evidence)]
    reorder(card)
    return card


def _append_to_answer(card: dict[str, Any], answer: Answer, now: datetime) -> dict[str, Any]:
    """Revise the answer by adding the follow-on message to its note and evidence; keep its ruling number."""
    current = card["answer"]
    recorded = dict(current)
    if answer.option is not None:
        found = option_refs.resolve(card.get("options", []), answer.option, "--option", [])
        if found is None:
            raise ArgumentError(f"argument --option: invalid {answer.option!r}: --append cannot add an option; "
                                "name one of the card's options")
        recorded["option"] = found
    recorded["note"] = f"{current['note']}\n{answer.note}" if "note" in current else answer.note
    for name, value in (("by", answer.by), ("record", answer.record)):
        if value is not None:
            recorded[name] = value
    recorded["evidence"] = [*current["evidence"], dict(answer.evidence)]
    recorded["recorded_by"] = dict(answer.recorded_by)
    recorded["at"] = timestamp(now)
    if "interim_result" in recorded:
        recorded["interim_result"] = "confirmed" if recorded.get("option") == card["interim"]["option"] \
            else "overturned"
    card["revisions"] = [*card.get("revisions", []), current]
    card["answer"] = recorded
    reorder(card)
    return card


def check_evidence_time(when: str, now: datetime) -> None:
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
    if not revise and card["status"] not in UNRESOLVED:
        raise DecisionLogError(f"Card {letter} is {card['status']}, not open")


def _answer_option(card: dict[str, Any], answer: Answer, now: datetime, notes: list[str]) -> str | None:
    """Return the ID of the option the answer names, adding the option to the card when it has none such."""
    if answer.option is None:
        if answer.option_text is None:
            return None
        return _add_option(card, answer.option_text, now, notes, given=answer.option_text)
    found = option_refs.resolve(card.get("options", []), answer.option, "--option", notes)
    if found is not None:
        _check_option_text(card, found, answer.option_text)
        return found
    text = answer.option_text or option_refs.parse_reference(answer.option)[1]
    return _add_option(card, text, now, notes, given=answer.option)


def _check_option_text(card: dict[str, Any], found: str, option_text: str | None) -> None:
    """Refuse --option-text that differs from the text of the existing option --option names."""
    text = next(option["text"] for option in card["options"] if option["id"] == found)
    if option_text is None or option_text.strip().casefold() == text.strip().casefold():
        return
    raise ArgumentError(f"argument --option-text: invalid {option_text!r}: --option names option {found} ({text}); "
                        f"answer it with --option {found} alone, or add the new option with "
                        f"--option-text {shlex.quote(option_text)} alone")


def _add_option(card: dict[str, Any], text: str, now: datetime, notes: list[str], given: str) -> str:
    """Append an option with the next unused letter, keeping the option list from before in option_history."""
    options = card.get("options", [])
    if len(options) >= 26 or (options and options[-1]["id"] == "Z"):
        raise ArgumentError(f"Card {card['letter']} already holds 26 options, so the answer cannot add one")
    added = string.ascii_uppercase[string.ascii_uppercase.index(options[-1]["id"]) + 1] if options else "A"
    notes.append(f"added option {added}: {text}")
    card["option_history"] = [*card.get("option_history", []),
                              {"at": timestamp(now), "options": [dict(option) for option in options], "given": given}]
    card["options"] = [*options, {"id": added, "text": text}]
    return added
