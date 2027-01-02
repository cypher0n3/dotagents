"""Loading, validating, locking, and atomically writing the decision log file (spec: docs/specs/decision-log.md)."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import file_repair, locked_file, schema_lite, yaml_lite
from .cards import UNRESOLVED, card_answers, card_rulings
from .errors import DecisionLogError

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "assets" / "decision-log-schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
TOOL = yaml_lite.Tool("decision-log", "decision_log.py")
SECTIONS = ("open", "answered")
# The fields only a ruling card holds, and the ones it must not.
RULING_FIELDS = ("statement", "evidence", "scope", "tags", "ruling")
NOT_RULING_FIELDS = ("question", "options", "recommendation", "silent_default", "answer")


def load(path: Path) -> dict[str, Any]:
    """Load and validate the log; raise DecisionLogError when it is missing or invalid."""
    try:
        data = yaml_lite.load(path)
    except FileNotFoundError as e:
        raise not_found(path) from e
    except yaml_lite.YamlLiteError as e:
        raise DecisionLogError(f"Cannot parse {path}: {e}") from e
    validate(data)
    return data


def not_found(path: Path) -> DecisionLogError:
    """Return the error for a log that does not exist yet."""
    return DecisionLogError(f"File not found: {path} (run init first)")


def validate(data: Any) -> None:
    """Raise DecisionLogError unless data matches the schema and the rules it cannot express."""
    try:
        schema_lite.validate(data, SCHEMA)
    except schema_lite.SchemaValidationError as e:
        raise DecisionLogError(f"Schema validation failed: {e}") from e
    _check_rules(data)
    _check_rulings(data)


def _check_rulings(data: dict[str, Any]) -> None:
    seen: set[int] = set()
    for section in SECTIONS:
        for card in data[section]:
            for ruling in card_rulings(card):
                _check_ruling(data, seen, ruling)


def _check_ruling(data: dict[str, Any], seen: set[int], ruling: int) -> None:
    if ruling in seen:
        raise DecisionLogError(f"Duplicate ruling number: {ruling}")
    if ruling > data["meta"]["last_ruling"]:
        raise DecisionLogError(f"Ruling {ruling} exceeds meta.last_ruling")
    seen.add(ruling)


def _check_rules(data: dict[str, Any]) -> None:
    letters: set[str] = set()
    open_keys: set[str] = set()
    for section in SECTIONS:
        for card in data[section]:
            _check_card(card, section)
            if card["letter"] in letters:
                raise DecisionLogError(f"Duplicate letter: {card['letter']}")
            letters.add(card["letter"])
            if _holds_key(card) and "key" in card:
                if card["key"] in open_keys:
                    raise DecisionLogError(f"Two open cards hold key: {card['key']}")
                open_keys.add(card["key"])
    cards = {card["letter"]: card for section in SECTIONS for card in data[section]}
    for card in cards.values():
        _check_links(card, cards)


def _holds_key(card: dict[str, Any]) -> bool:
    """Return whether the card's key is taken: it is unresolved, or it is an answered ruling card."""
    return card["status"] in UNRESOLVED or (card["type"] == "ruling" and card["status"] == "answered")


def _check_links(card: dict[str, Any], cards: dict[str, dict[str, Any]]) -> None:
    """Check the letters a card cites: what supersedes it, its parent, and the card it follows up."""
    letter = card["letter"]
    target = card.get("closed", {}).get("superseded_by")
    if target is not None and target not in cards:
        raise DecisionLogError(f"Card {letter} is superseded by unknown card {target}")
    if "follows" in card and card["follows"] not in cards:
        raise DecisionLogError(f"Card {letter} follows unknown card {card['follows']}")
    if ("session" in card) != ("ask" in card):
        raise DecisionLogError(f"Card {letter} must hold an ask label exactly when it is in a session")
    if "parent" not in card:
        return
    parent = cards.get(card["parent"])
    if parent is None or "parent" in parent or parent.get("session") != card.get("session"):
        raise DecisionLogError(f"Card {letter} must have a top-level parent card in its own session")


def _check_card(card: dict[str, Any], section: str) -> None:
    letter, status = card["letter"], card["status"]
    if section == "answered" and status == "open":
        raise DecisionLogError(f"Card {letter} is archived but still open")
    if ("historical" in card) != ("recorded_at" in card):
        raise DecisionLogError(f"Card {letter} must hold both historical and recorded_at, or neither")
    if ("answer" in card) != (status == "answered" and card["type"] != "ruling"):
        raise DecisionLogError(f"Card {letter} must hold an answer exactly when it is answered")
    if ("closed" in card) != (status in ("withdrawn", "superseded")):
        raise DecisionLogError(f"Card {letter} must hold closed exactly when it is withdrawn or superseded")
    if ("superseded_by" in card.get("closed", {})) != (status == "superseded"):
        raise DecisionLogError(f"Card {letter} must name superseded_by exactly when it is superseded")
    if "revisions" in card and "answer" not in card and card["type"] != "ruling":
        raise DecisionLogError(f"Card {letter} holds revisions but no answer")
    _check_type(card)
    _check_repeated_rulings(card)
    _check_options(card)
    _check_interim(card)


def _check_repeated_rulings(card: dict[str, Any]) -> None:
    """A ruling number may repeat within a card only across the consecutive answers of an append chain that ends
    at the current answer."""
    numbers = [answer.get("ruling") for answer in card_answers(card)]
    for number in {number for number in numbers if number is not None and numbers.count(number) > 1}:
        positions = [index for index, value in enumerate(numbers) if value == number]
        if positions != list(range(positions[0], len(numbers))):
            raise DecisionLogError(f"Card {card['letter']} repeats ruling {number} outside a run of appended "
                                   "answers ending at the current answer")


def _check_type(card: dict[str, Any]) -> None:
    """A decision needs options, a recommendation, a silent default, and numbered rulings; a question needs an
    owner and context and has no silent default."""
    letter = card["letter"]
    if card["type"] == "ruling":
        _check_ruling_card(card)
        return
    stray = [name for name in RULING_FIELDS if name in card]
    if stray:
        raise DecisionLogError(f"Card {letter} is not a ruling but holds {', '.join(stray)}")
    if "question" not in card:
        raise DecisionLogError(f"Card {letter} lacks question")
    if card["type"] == "decision":
        missing = [name for name in ("options", "recommendation", "silent_default") if name not in card]
        if missing:
            raise DecisionLogError(f"Decision {letter} lacks {', '.join(missing)}")
        if any("ruling" not in answer for answer in card_answers(card)):
            raise DecisionLogError(f"Decision {letter} has an answer without a ruling number")
        return
    missing = [name for name in ("owner", "context") if name not in card]
    if missing:
        raise DecisionLogError(f"Question {letter} lacks {', '.join(missing)}")
    if "silent_default" in card:
        raise DecisionLogError(f"Question {letter} has a silent default; promote it to a decision first")


def _check_ruling_card(card: dict[str, Any]) -> None:
    """A ruling card holds a statement, evidence, and a ruling number, is answered or superseded, and holds no
    question, options, recommendation, or answer."""
    letter = card["letter"]
    missing = [name for name in ("statement", "evidence", "ruling") if name not in card]
    if missing:
        raise DecisionLogError(f"Ruling {letter} lacks {', '.join(missing)}")
    if not card["evidence"]:
        raise DecisionLogError(f"Ruling {letter} has no evidence")
    if card["status"] not in ("answered", "superseded"):
        raise DecisionLogError(f"Ruling {letter} is {card['status']}; it can only be answered or superseded")
    stray = [name for name in NOT_RULING_FIELDS if name in card]
    if stray:
        raise DecisionLogError(f"Ruling {letter} must not hold {', '.join(stray)}")


def _check_interim(card: dict[str, Any]) -> None:
    """An interim block exists when the card is interim or an answer carries an interim result, and it names an
    option the card holds; a withdrawn or superseded card keeps it as audit."""
    letter, status = card["letter"], card["status"]
    resulted = any("interim_result" in answer for answer in card_answers(card))
    needed = status == "interim" or resulted
    allowed = needed or status in ("withdrawn", "superseded")
    if "interim" not in card:
        if needed:
            raise DecisionLogError(f"Card {letter} must hold an interim block when it is interim or has an interim "
                                   "result")
        return
    if not allowed:
        raise DecisionLogError(f"Card {letter} holds an interim block but is {status} with no interim result")
    if card["interim"]["option"] not in [option["id"] for option in card.get("options", [])]:
        raise DecisionLogError(f"Card {letter} has an interim ruling for an unknown option")


def _check_options(card: dict[str, Any]) -> None:
    letter = card["letter"]
    option_ids = [option["id"] for option in card.get("options", [])]
    if "options" in card and not 1 <= len(option_ids) <= 26:
        raise DecisionLogError(f"Card {letter} must have between 1 and 26 options")
    for entry in card.get("option_history", []):
        if entry["options"] != card.get("options", [])[:len(entry["options"])]:
            raise DecisionLogError(f"Card {letter} has option_history that is not a prefix of its options")
    if len(set(option_ids)) != len(option_ids):
        raise DecisionLogError(f"Card {letter} repeats an option ID")
    if "recommendation" in card and card["recommendation"]["option"] not in option_ids:
        raise DecisionLogError(f"Card {letter} recommends an unknown option")
    for answer in card_answers(card):
        if not answer["evidence"]:
            raise DecisionLogError(f"Card {letter} has an answer without evidence")
        if "option" not in answer and "note" not in answer:
            raise DecisionLogError(f"Card {letter} has an answer with neither option nor note")
        if "option" in answer and answer["option"] not in option_ids:
            raise DecisionLogError(f"Card {letter} answers with an unknown option")


@contextlib.contextmanager
def locked(path: Path) -> Iterator[Path]:
    """Hold the log's exclusive lock from before a read until after the write; yield the resolved path."""
    # Enter the lock outside the with body, so an OSError raised by the caller's own code is not
    # reported as a lock failure.
    with contextlib.ExitStack() as stack:
        try:
            real = stack.enter_context(locked_file.locked(path))
        except OSError as e:
            raise DecisionLogError(f"Cannot lock {path}: {e}") from e
        yield real


def write(data: dict[str, Any], path: Path) -> None:
    """Validate data, then replace path with it in one synced rename; raise DecisionLogError on failure."""
    validate(data)
    file_repair.schema_order(data, SCHEMA)
    try:
        locked_file.write_text_atomic(path, yaml_lite.dumps_stamped(data, TOOL))
    except OSError as e:
        raise DecisionLogError(f"Cannot write {path}: {e}") from e
