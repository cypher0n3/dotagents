"""Render a session's cards as a Markdown "Resolved Questions" section: lists, not tables, one sentence per line."""

from __future__ import annotations

import re
from typing import Any

from .cards import session_cards
from .errors import DecisionLogError

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[`])")


def sentences(text: str) -> list[str]:
    """Return text split into sentences, with runs of whitespace, newlines included, made single spaces."""
    return _SENTENCE_END.split(" ".join(text.split()))


def item(label: str, text: str, indent: int = 0) -> list[str]:
    """Return a list item `- label: text`, continuing each further sentence on its own indented line."""
    first, *rest = sentences(text)
    pad = " " * indent
    head = f"{pad}- {label}: {first}" if label else f"{pad}- {first}"
    return [head, *(f"{pad}  {sentence}" for sentence in rest)]


def export_session(data: dict[str, Any], session: str) -> str:
    """Return the Markdown section for a session: a heading per card in ask order, sub-questions one level down."""
    cards = session_cards(data, session)
    if not cards:
        raise DecisionLogError(f"No cards in session {session!r}")
    log_id = data["meta"]["id"]
    asks = {card["letter"]: card["ask"] for card in cards}
    lines = ["## Resolved Questions", "",
             f"The questions of session `{session}` in decision log `{log_id}`, in the order they were asked.", ""]
    for card in cards:
        level = "####" if "parent" in card else "###"
        lines += [f"{level} {card['ask']}", "", *_card_lines(card, log_id, asks), ""]
    return "\n".join(lines)


def _card_lines(card: dict[str, Any], log_id: str, asks: dict[str, str]) -> list[str]:
    lines = [f"- Card: `{log_id}:{card['letter']}`, a {card['type']}, {card['status']}"]
    if "follows" in card:
        cited = asks.get(card["follows"], card["follows"])
        lines.append(f"- Follows up: {cited} (`{log_id}:{card['follows']}`)")
    if "historical" in card:
        lines.append(f"- Historical: dated {card['created']}, recorded {card['recorded_at']}")
    lines += item("Question", card["question"])
    if "context" in card:
        lines += item("Context", card["context"])
    if "owner" in card:
        lines.append(f"- Owner: {card['owner']}")
    lines += _choice_lines(card)
    if "answer" in card:
        lines += _answer_lines("Decision" if card["type"] == "decision" else "Answer", card["answer"], card, log_id)
    if card.get("revisions"):
        lines.append("- Revisions, oldest first:")
        for number, previous in enumerate(card["revisions"], start=1):
            lines += _answer_lines(f"Revision {number}", previous, card, log_id, indent=2)
    if "closed" in card:
        lines += item("Closed", card["closed"]["reason"])
    return lines


def _choice_lines(card: dict[str, Any]) -> list[str]:
    lines = []
    recommended = card.get("recommendation", {}).get("option")
    if card.get("options"):
        lines.append("- Options:")
        for option in card["options"]:
            suffix = " (recommended)" if option["id"] == recommended else ""
            lines += item(option["id"], option["text"] + suffix, indent=2)
    if recommended is not None:
        lines.append(f"- Recommendation: {recommended}")
        lines += item("", card["recommendation"]["reason"], indent=2)
    if "silent_default" in card:
        lines += item("Silent default", card["silent_default"]["text"])
    return lines


def _answer_lines(label: str, answer: dict[str, Any], card: dict[str, Any], log_id: str,
                  indent: int = 0) -> list[str]:
    pad = " " * indent
    texts = {option["id"]: option["text"] for option in card.get("options", [])}
    if "option" in answer:
        lines = item(label, f"{answer['option']}, {texts[answer['option']]}", indent)
    else:
        lines = [f"{pad}- {label}:"]
    inner = indent + 2
    if "note" in answer:
        lines += item("Note", answer["note"], inner)
    if "ruling" in answer:
        lines.append(f"{pad}  - Ruling: `{log_id}:{answer['ruling']}`")
    if "by" in answer:
        lines.append(f"{pad}  - By: {answer['by']}")
    for evidence in answer["evidence"]:
        lines.append(f"{pad}  - Evidence, given in {evidence['where']} at {evidence['when']}:")
        quote = sentences(f'"{evidence["quote"]}"')
        lines += [f"{pad}    - {quote[0]}", *(f"{pad}      {sentence}" for sentence in quote[1:])]
    return lines
