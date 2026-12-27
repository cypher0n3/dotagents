"""The items fleet_search.py searches: decision cards, work log entries, tasks, and inbox messages.

Each reader returns Items with their searchable parts, and reads files as they are, with no repair or validation.
Spec: docs/specs/fleet-search.md.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import cli_tolerance, mail
from .board import CLOSED, status as task_status
from .yamlio import load_mapping, plain

SOURCES = ("decision", "worklog", "todos", "mail")
# Where a part sits in the ranking: the title or key first, then the question or description, then the rest.
TITLE, DESCRIPTION, BODY = 0, 1, 2
_DAY_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.yaml")


@dataclass(frozen=True)
class Part:
    """One searchable text of an item: the field it came from and its rank tier."""

    tier: int
    name: str
    text: str


@dataclass(frozen=True)
class Item:
    """One thing a search can find; ref is its id as `-l` names it."""

    source: str
    path: Path
    ref: str
    card: dict
    parts: list[Part]
    when: datetime | None
    open: bool
    extra: dict = field(default_factory=dict)


def moment(*values: object) -> datetime | None:
    """Return the latest moment any of values names, or None when none names one."""
    found = [cli_tolerance.parse_timestamp(str(value)) for value in values if value]
    return max((when for when in found if when is not None), default=None)


def _texts(name: str, tier: int, values: object) -> list[Part]:
    """Return one Part per non-empty string in values, a string or a list of them."""
    listed = values if isinstance(values, list) else [values]
    return [Part(tier, name, value) for value in listed if isinstance(value, str) and value]


def decisions(path: Path) -> list[Item]:
    """Return every card of a decision log, the archived ones too."""
    data = load_mapping(path)
    items = []
    for section in ("open", "answered"):
        for card in plain(data.get(section) or []):
            answer = card.get("answer") or {}
            parts = [*_texts("key", TITLE, card.get("key")), *_texts("question", DESCRIPTION, card.get("question")),
                     *_texts("context", DESCRIPTION, card.get("context")),
                     *_texts("options", DESCRIPTION, [option.get("text") for option in card.get("options") or []
                                                      if isinstance(option, dict)]),
                     *_texts("answer", BODY, answer.get("note"))]
            when = moment((answer or card.get("closed") or {}).get("at") or card.get("created"))
            items.append(Item("decision", path, str(card.get("letter")), card, parts, when,
                              card.get("status") == "open"))
    return items


def worklog_files(root: Path) -> list[Path]:
    """Return every day file under a work log root, newest first."""
    found = [path for path in root.glob("????-??-*/*.yaml") if _DAY_FILE.fullmatch(path.name) and path.is_file()]
    return sorted(found, key=lambda path: (path.name, path.parent.name), reverse=True)


def day(path: Path) -> list[Item]:
    """Return the entries of one day file; an entry is named date@zone-code:number, as `work_log.py show` reads it."""
    code = path.parent.name[len("YYYY-MM-"):]
    items = []
    for entry in plain(load_mapping(path).get("entries") or []):
        appends = [item for item in entry.get("appends") or [] if isinstance(item, dict)]
        parts = [*_texts("title", TITLE, entry.get("title")), *_texts("body", BODY, entry.get("body")),
                 *_texts("appends", BODY, [item.get("text") for item in appends])]
        when = moment(entry.get("created"), *(item.get("at") for item in appends))
        items.append(Item("worklog", path, f"{path.stem}@{code}:{entry.get('id')}", entry, parts, when, False))
    return items


def tasks(path: Path) -> list[Item]:
    """Return every task of a board, done and cancelled ones and subtasks included; a subtask names its parent."""
    return list(_walk(plain(load_mapping(path).get("todos") or []), path, None))


def _walk(raw_tasks: list, path: Path, parent: str | None) -> Iterator[Item]:
    for task in raw_tasks:
        if not isinstance(task, dict):
            continue
        refs = [str(ref.get("id")) for ref in task.get("refs") or [] if isinstance(ref, dict) and ref.get("id")]
        parts = [*_texts("id", TITLE, task.get("id")), *_texts("title", TITLE, task.get("title")),
                 *_texts("description", DESCRIPTION, task.get("description")), *_texts("refs", DESCRIPTION, refs)]
        history = [step.get("at") for step in task.get("status_history") or [] if isinstance(step, dict)]
        card = {key: value for key, value in task.items() if key != "subtasks"}
        yield Item("todos", path, str(task.get("id")), card, parts,
                   moment(task.get("created"), task.get("completed"), *history),
                   task_status(task) not in CLOSED, {"parent": parent} if parent else {})
        yield from _walk(task.get("subtasks") or [], path, str(task.get("id")))


def messages(inbox: Path, agent: str, senders: list[str]) -> list[Item]:
    """Return the unread and read messages of one inbox; the dead/ folder is never read."""
    items = []
    for found in mail.items(inbox, True, senders):
        text = mail.body(found)
        parts = [*_texts("subject", TITLE, found.subject), *_texts("from", DESCRIPTION, found.sender),
                 *_texts("text", BODY, text)]
        items.append(Item("mail", found.path, f"{agent}/{found.id}", {**found.listing(), "text": text}, parts,
                          moment(found.sent), found.state == "unread", {"inbox": agent}))
    return items
