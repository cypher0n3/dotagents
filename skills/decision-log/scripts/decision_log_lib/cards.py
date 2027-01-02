"""Card rules: letters, opening, promoting, closing, archiving, listing, and checking cards.

Every function here works on loaded data and an explicit time, without I/O.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from . import option_refs
from .errors import ArgumentError, DecisionLogError

STATUSES = ("open", "interim", "answered", "withdrawn", "superseded")
TYPES = ("decision", "question", "ruling")
# The statuses of a card nobody has resolved: it is listed by default and still blocks its work.
UNRESOLVED = ("open", "interim")
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# The order a card's keys are written in.
CARD_KEYS = ("letter", "type", "key", "session", "ask", "parent", "follows", "question", "statement", "evidence",
             "scope", "tags", "ruling", "context", "owner", "options", "option_history", "recommendation",
             "silent_default", "status", "interim", "requester", "blocks",
             "created", "historical", "recorded_at", "answer", "revisions", "closed")
_LETTER = re.compile(r"[A-Z]+")
_DURATION = re.compile(r"^(\d+)([mhd])$")
_DURATION_UNITS = {"m": "minutes", "h": "hours", "d": "days"}
_ASK = re.compile(r"^Q(\d+)([a-z]?)$")

# Exit codes of `check`.
CHECK_OPEN = 0
CHECK_RESOLVED = 3
CHECK_MISSING = 4


@dataclass
class Choices:
    """A card's options, recommendation, and silent default as given on the command line."""

    options: list[str] = field(default_factory=list)
    recommend: str | None = None
    reason: str | None = None
    default: str | None = None
    deadline: str | None = None


@dataclass
class Placement:
    """Where a card sits in a grill-me session: the session, its parent card, and the card it follows up."""

    session: str | None = None
    parent: str | None = None
    follows: str | None = None


@dataclass
class NewCard:
    """The caller-supplied fields of a card that `add` opens; at, a past timestamp, makes it a historical card."""

    question: str
    choices: Choices
    type: str = "decision"
    owner: str | None = None
    context: str | None = None
    placement: Placement = field(default_factory=Placement)
    requester: str | None = None
    blocks: list[str] = field(default_factory=list)
    key: str | None = None
    at: str | None = None
    supersedes: list[str] = field(default_factory=list)


def timestamp(moment: datetime) -> str:
    """Return moment as a UTC timestamp string."""
    return moment.astimezone(timezone.utc).strftime(TIMESTAMP_FORMAT)


def is_duration(value: str) -> bool:
    """Return whether value is a deadline duration such as 24h."""
    return _DURATION.match(value) is not None


def parse_duration(value: str) -> timedelta | None:
    """Return a duration such as 30m, 24h, or 7d as a timedelta, or None when value is not one."""
    match = _DURATION.match(value)
    return timedelta(**{_DURATION_UNITS[match.group(2)]: int(match.group(1))}) if match else None


def parse_deadline(value: str, now: datetime) -> str:
    """Return the timestamp for a deadline given as a timestamp or a duration such as 24h."""
    delta = parse_duration(value)
    if delta is not None:
        return timestamp(now + delta)
    try:
        datetime.strptime(value, TIMESTAMP_FORMAT)
    except ValueError as e:
        raise ArgumentError(f"Invalid deadline {value!r}: use YYYY-MM-DDTHH:MM:SSZ or a duration such as 24h") from e
    return value


def parse_citation(text: str, log_id: str) -> tuple[str, str | int]:
    """Return ("letter", A) or ("ruling", 3) for A, 3, <log-id>:A, or <log-id>:3; refuse another log's citation."""
    cited_log, separator, local = text.rpartition(":")
    if separator and cited_log != log_id:
        raise ArgumentError(f"{text} cites log {cited_log!r}, but this log is {log_id!r}")
    if local.isascii() and local.isdigit():
        return "ruling", int(local)
    if _LETTER.fullmatch(local):
        return "letter", local
    raise ArgumentError(f"Invalid citation {text!r}: use a letter, a ruling number, or <log-id>:<either>")


def find_cited(data: dict[str, Any], text: str) -> tuple[str, dict[str, Any]]:
    """Return the section and card a citation names, or raise DecisionLogError."""
    kind, value = parse_citation(text, data["meta"]["id"])
    if kind == "ruling":
        return find_ruling(data, int(value))
    return require(data, str(value))


def cited_letter(data: dict[str, Any], text: str) -> str:
    """Return the letter in a letter citation, refusing a ruling citation."""
    kind, value = parse_citation(text, data["meta"]["id"])
    if kind != "letter":
        raise ArgumentError(f"{text} cites a ruling; this command takes a card letter")
    return str(value)


def letter_value(letter: str) -> int:
    """Return the spreadsheet-column number of a letter: A is 1, Z is 26, AA is 27."""
    value = 0
    for char in letter:
        value = value * 26 + string.ascii_uppercase.index(char) + 1
    return value


def value_letter(value: int) -> str:
    """Return the letter for a spreadsheet-column number, the inverse of letter_value."""
    letters = ""
    while value > 0:
        value, remainder = divmod(value - 1, 26)
        letters = string.ascii_uppercase[remainder] + letters
    return letters


def all_cards(data: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Return every card with its section, open section first."""
    return [(section, card) for section in ("open", "answered") for card in data[section]]


def next_letter(data: dict[str, Any]) -> str:
    """Return the letter after the highest letter in either section."""
    highest = max((letter_value(card["letter"]) for _, card in all_cards(data)), default=0)
    return value_letter(highest + 1)


def card_answers(card: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every answer a card holds, oldest first: its revisions, then its current answer.

    A ruling card holds none; its revisions are earlier statements, not answers.
    """
    if card["type"] == "ruling":
        return []
    return [*card.get("revisions", []), *([card["answer"]] if "answer" in card else [])]


def card_rulings(card: dict[str, Any]) -> list[int]:
    """Return every ruling number a card holds once: a ruling card's own, or those of its answers."""
    if card["type"] == "ruling":
        return [card["ruling"]] if "ruling" in card else []
    return list(dict.fromkeys(answer["ruling"] for answer in card_answers(card) if "ruling" in answer))


def find_ruling(data: dict[str, Any], ruling: int) -> tuple[str, dict[str, Any]]:
    """Return the section and card holding ruling number, current or revised, or raise DecisionLogError."""
    for section, card in all_cards(data):
        if ruling in card_rulings(card):
            return section, card
    raise DecisionLogError(f"No card with ruling {ruling}")


def find(data: dict[str, Any], letter: str) -> tuple[str, dict[str, Any]] | None:
    """Return the section and card holding letter, or None."""
    for section, card in all_cards(data):
        if card["letter"] == letter:
            return section, card
    return None


def require(data: dict[str, Any], letter: str) -> tuple[str, dict[str, Any]]:
    """Return the section and card holding letter, or raise DecisionLogError."""
    found = find(data, letter)
    if found is None:
        raise DecisionLogError(f"No card with letter {letter}")
    return found


def require_open(data: dict[str, Any], letter: str, *, interim: bool = False) -> dict[str, Any]:
    """Return the open card holding letter, or raise DecisionLogError; interim also takes an interim card."""
    _, card = require(data, letter)
    if card["status"] != "open" and not (interim and card["status"] == "interim"):
        raise DecisionLogError(f"Card {letter} is {card['status']}, not open")
    return card


def reorder(card: dict[str, Any]) -> None:
    """Put a card's keys back in CARD_KEYS order, in place, keeping each key's comments and layout.

    Each key is moved to the end with the plain dict operations, which leave the yaml_lite comment records alone.
    """
    for name in [name for name in CARD_KEYS if name in card]:
        dict.__setitem__(card, name, dict.pop(card, name))


def ask_key(card: dict[str, Any]) -> tuple[int, str]:
    """Return a card's place in its session's ask sequence: Q7 sorts before Q7a, and Q7a before Q8."""
    match = _ASK.match(card.get("ask", ""))
    return (int(match.group(1)), match.group(2)) if match else (0, "")


def session_cards(data: dict[str, Any], session: str) -> list[dict[str, Any]]:
    """Return the cards of a session in ask order."""
    return sorted((card for _, card in all_cards(data) if card.get("session") == session), key=ask_key)


def add_card(data: dict[str, Any], new: NewCard, now: datetime, notes: list[str]) -> dict[str, Any]:
    """Open a card, or report the open card that already holds new.key; return the add result."""
    if new.key is not None:
        for card in data["open"]:
            if card["status"] in UNRESOLVED and card.get("key") == new.key:
                return {"letter": card["letter"], "created": False}
    new.choices.options = option_refs.clean_texts(new.choices.options, notes)
    if new.key is None:
        for card in data["open"]:
            if card["status"] == "open" and _same_request(card, new):
                notes.append("returned the existing card, which already holds this request")
                return {"letter": card["letter"], "created": False}
    card = _build_card(data, new, next_letter(data), now, notes)
    supersede_cards(data, new.supersedes, card["letter"], now)
    data["open"].append(card)
    result = {"letter": card["letter"], "created": True}
    if "ask" in card:
        result["ask"] = card["ask"]
    return result


def _same_request(card: dict[str, Any], new: NewCard) -> bool:
    """Return whether card holds the type, question, and option texts of new, in the same order.

    A historical request matches only a historical card dated at the same time.
    """
    if new.at is not None and ("historical" not in card or card["created"] != new.at):
        return False
    texts = [option["text"] for option in card.get("options", [])]
    return card["type"] == new.type and card["question"] == new.question and texts == new.choices.options


def _build_card(data: dict[str, Any], new: NewCard, letter: str, now: datetime,
                notes: list[str]) -> dict[str, Any]:
    if new.type == "question" and new.choices.default is not None:
        raise ArgumentError("A question has no silent default; promote it to a decision to give one")
    card: dict[str, Any] = {"letter": letter, "type": new.type, "question": new.question, "status": "open",
                            "created": new.at or timestamp(now)}
    if new.at is not None:
        card.update(historical=True, recorded_at=timestamp(now))
    optional = {"key": new.key, "context": new.context, "owner": new.owner, "requester": new.requester,
                "blocks": list(new.blocks) or None}
    card.update({name: value for name, value in optional.items() if value is not None})
    card.update(_placement(data, new.placement))
    card.update(_choices(new.choices, now, notes, decision=new.type == "decision"))
    reorder(card)
    return card


def _placement(data: dict[str, Any], placement: Placement) -> dict[str, Any]:
    """Return the session, ask label, parent, and follows fields for a new card."""
    fields: dict[str, Any] = {}
    session = placement.session
    if placement.parent is not None:
        _, parent = require(data, placement.parent)
        if "session" not in parent or "parent" in parent:
            raise DecisionLogError(f"Card {placement.parent} is not a top-level card of a session")
        if session is not None and session != parent["session"]:
            raise DecisionLogError(f"Card {placement.parent} is in session {parent['session']!r}, not {session!r}")
        session = parent["session"]
        fields["parent"] = placement.parent
    if placement.follows is not None:
        fields["follows"] = require(data, placement.follows)[1]["letter"]
    if session is not None:
        fields["session"] = session
        fields["ask"] = _next_ask(data, session, placement.parent)
    return fields


def _next_ask(data: dict[str, Any], session: str, parent: str | None) -> str:
    cards = session_cards(data, session)
    if parent is None:
        return f"Q{max((ask_key(card)[0] for card in cards), default=0) + 1}"
    children = [card for card in cards if card.get("parent") == parent]
    if len(children) >= 26:
        raise DecisionLogError(f"Card {parent} already has 26 sub-questions")
    return f"{require(data, parent)[1]['ask']}{string.ascii_lowercase[len(children)]}"


def _choices(choices: Choices, now: datetime, notes: list[str], *, decision: bool) -> dict[str, Any]:
    """Return a card's options, recommendation, and silent default; a decision needs all three."""
    if decision and (len(choices.options) < 2 or None in (choices.recommend, choices.reason, choices.default)):
        raise ArgumentError("A decision needs at least two --option, --recommend, --reason, and --default")
    fields: dict[str, Any] = {}
    if choices.options:
        if not 2 <= len(choices.options) <= 26:
            raise ArgumentError("A card needs between 2 and 26 options")
        fields["options"] = [{"id": string.ascii_uppercase[i], "text": text} for i, text in enumerate(choices.options)]
    if (choices.recommend is None) != (choices.reason is None):
        raise ArgumentError("--recommend and --reason go together")
    if choices.recommend is not None:
        options = fields.get("options", [])
        found = option_refs.resolve(options, choices.recommend, "--recommend", notes)
        if found is None:
            raise option_refs.unknown_option(options, choices.recommend, "--recommend")
        fields["recommendation"] = {"option": found, "reason": choices.reason}
    if choices.default is None:
        if choices.deadline is not None:
            raise ArgumentError("--deadline needs --default")
        return fields
    fields["silent_default"] = {"text": choices.default}
    if choices.deadline is not None:
        fields["silent_default"]["deadline"] = parse_deadline(choices.deadline, now)
    return fields


def promote_card(data: dict[str, Any], letter: str, choices: Choices, now: datetime,
                 notes: list[str]) -> dict[str, Any]:
    """Turn an open question into a decision, keeping its options and recommendation unless choices replace them."""
    card = require_open(data, letter)
    if card["type"] != "question":
        raise DecisionLogError(f"Card {letter} is already a decision")
    recommendation = card.get("recommendation", {})
    if choices.options and choices.recommend is None:
        recommendation = {}
    given = option_refs.clean_texts(choices.options, notes)
    merged = Choices(options=given or [option["text"] for option in card.get("options", [])],
                     recommend=choices.recommend or recommendation.get("option"),
                     reason=choices.reason or recommendation.get("reason"),
                     default=choices.default, deadline=choices.deadline)
    card.update(_choices(merged, now, notes, decision=True), type="decision")
    reorder(card)
    return card


def close_card(data: dict[str, Any], letter: str, reason: str, superseded_by: str | None,
               now: datetime) -> dict[str, Any]:
    """Withdraw an open or interim card, or mark it superseded by another card; return the card."""
    card = require_open(data, letter, interim=True)
    closed = {"reason": reason}
    if superseded_by is not None:
        if superseded_by == letter:
            raise DecisionLogError(f"Card {letter} cannot supersede itself")
        require(data, superseded_by)
        closed["superseded_by"] = superseded_by
    closed["at"] = timestamp(now)
    card["status"] = "superseded" if superseded_by is not None else "withdrawn"
    card["closed"] = closed
    return card


def supersede_cards(data: dict[str, Any], letters: list[str], replacement: str, now: datetime) -> None:
    """Mark each named open, interim, or answered ruling card superseded by replacement.

    A refusal leaves every card as it was.
    """
    targets = []
    for letter in dict.fromkeys(letters):
        _, card = require(data, letter)
        if card["status"] not in UNRESOLVED and not (card["type"] == "ruling" and card["status"] == "answered"):
            raise DecisionLogError(f"Card {letter} is {card['status']}, not open")
        targets.append(card)
    for card in targets:
        card["status"] = "superseded"
        card["closed"] = {"reason": f"Superseded by {replacement}", "superseded_by": replacement,
                          "at": timestamp(now)}


def close_by_key(data: dict[str, Any], key: str, reason: str, now: datetime) -> list[str]:
    """Withdraw every open card holding key; return their letters, possibly none."""
    letters = [card["letter"] for card in data["open"] if card["status"] in UNRESOLVED and card.get("key") == key]
    for letter in letters:
        close_card(data, letter, reason, None, now)
    return letters


def archive_cards(data: dict[str, Any], letters: list[str]) -> list[str]:
    """Move the named resolved cards, or every resolved card, to the answered section."""
    if not letters:
        letters = [card["letter"] for card in data["open"] if card["status"] not in UNRESOLVED]
    moving = [_archivable(data, letter) for letter in letters]
    for card in moving:
        data["open"].remove(card)
        data["answered"].append(card)
    return [card["letter"] for card in moving]


def _archivable(data: dict[str, Any], letter: str) -> dict[str, Any]:
    section, card = require(data, letter)
    if section == "answered":
        raise DecisionLogError(f"Card {letter} is already archived")
    if card["status"] in UNRESOLVED:
        raise DecisionLogError(f"Card {letter} is still open")
    return card


def check_card(data: dict[str, Any], letter: str) -> tuple[dict[str, Any], int]:
    """Return the check report for letter and its exit code."""
    found = find(data, letter)
    if found is None:
        return {"letter": letter, "exists": False}, CHECK_MISSING
    _, card = found
    code = CHECK_OPEN if card["status"] in UNRESOLVED else CHECK_RESOLVED
    return {"letter": letter, "exists": True, "status": card["status"]}, code


def is_overdue(card: dict[str, Any], now: datetime) -> bool:
    """Return whether an open card's silent-default deadline has passed."""
    deadline = card.get("silent_default", {}).get("deadline")
    return card["status"] == "open" and deadline is not None and deadline <= timestamp(now)


def list_cards(data: dict[str, Any], filters: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Return summaries of the matching cards; a sub-question whose parent is listed nests under it.

    With a session filter the cards come in ask order, otherwise in file order, open section first.
    """
    matching = [(section, card) for section, card in all_cards(data) if _matches(card, filters, now)]
    if filters.get("session") is not None:
        matching.sort(key=lambda item: ask_key(item[1]))
    summaries = {card["letter"]: _summary(section, card, now) for section, card in matching}
    listed = []
    for _, card in matching:
        parent = summaries.get(card.get("parent", ""))
        if parent is None:
            listed.append(summaries[card["letter"]])
        else:
            parent.setdefault("subquestions", []).append(summaries[card["letter"]])
    return listed


def default_statuses(filters: dict[str, Any]) -> list[str]:
    """Return the statuses to match: the given ones, else every status when a ruling, session, or key names the
    cards, else open."""
    if filters.get("statuses"):
        return filters["statuses"]
    named = any(filters.get(name) is not None for name in ("ruling", "session", "key"))
    return ["all"] if named else list(UNRESOLVED)


def _matches(card: dict[str, Any], filters: dict[str, Any], now: datetime) -> bool:
    statuses = default_statuses(filters)
    checks = (
        "all" in statuses or card["status"] in statuses,
        not filters.get("overdue") or is_overdue(card, now),
        filters.get("key") is None or card.get("key") == filters["key"],
        filters.get("search") is None or filters["search"].accepts(_search_text(card)),
        filters.get("ruling") is None or filters["ruling"] in card_rulings(card),
        filters.get("type") is None or card["type"] == filters["type"],
        filters.get("session") is None or card.get("session") == filters["session"],
        filters.get("since") is None or changed_at(card) >= filters["since"],
        filters.get("until") is None or changed_at(card) <= filters["until"],
    )
    return all(checks)


def _search_text(card: dict[str, Any]) -> str:
    parts = [card.get("question", ""), card.get("context", ""), card.get("key", ""),
             card.get("answer", {}).get("note", ""), card.get("statement", ""), card.get("scope", "")]
    parts.extend(option["text"] for option in card.get("options", []))
    parts.extend(card.get("tags", []))
    parts.extend(entry["quote"] for entry in card.get("evidence", []))
    parts.extend(entry["quote"] for entry in card.get("answer", {}).get("evidence", []))
    return "\n".join(parts)


def changed_at(card: dict[str, Any]) -> str:
    """Return the current answer/closing recording time, or creation time for an open card.

    A ruling card's time is that of its latest append, which is when its last revision was replaced.
    """
    if card["type"] == "ruling" and card["status"] == "answered" and card.get("revisions"):
        return card["revisions"][-1]["at"]
    if card["status"] == "answered" and "answer" in card:
        return card["answer"]["at"]
    if card["status"] in ("withdrawn", "superseded"):
        return card["closed"]["at"]
    if card["status"] == "interim":
        return card["interim"]["at"]
    return card["created"]


def _summary(section: str, card: dict[str, Any], now: datetime) -> dict[str, Any]:
    summary = {"letter": card["letter"], "type": card["type"]}
    summary.update({name: card[name] for name in ("session", "ask", "owner") if name in card})
    summary.update(status=card["status"], section=section)
    if card["type"] == "ruling":
        summary.update({name: card[name] for name in ("statement", "scope", "tags") if name in card})
    else:
        summary["question"] = card["question"]
    summary["changed_at"] = changed_at(card)
    summary.update({name: card[name] for name in ("historical", "recorded_at") if name in card})
    deadline = card.get("silent_default", {}).get("deadline")
    if deadline is not None:
        summary["deadline"] = deadline
    answer = card.get("answer", {})
    if card["type"] == "ruling":
        summary.update(quote=card["evidence"][0]["quote"], ruling=card["ruling"])
    else:
        if "ruling" in answer:
            summary["ruling"] = answer["ruling"]
        if answer:
            summary["quote"] = answer["evidence"][0]["quote"]
    if is_overdue(card, now):
        summary["overdue"] = True
    return summary
