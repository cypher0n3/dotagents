"""Entry rules: citations, adding, appending, deleting, and filtering (spec: docs/specs/work-log.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date as Date, timedelta
from pathlib import Path
from typing import Any

from . import text_search
from .errors import ArgumentError, WorkLogError
from .store import code_of, instant

KINDS = ("done", "progress", "finding", "handoff", "note")
APPEND_KINDS = ("result", "landed", "note")
_CITATION = re.compile(r"(?:(?P<date>\d{4}-\d{2}-\d{2})(?:@(?P<code>[a-z0-9]+))?:)?(?P<number>\d+)")
_DAY = re.compile(r"(?P<date>\d{4}-\d{2}-\d{2}|today|yesterday)(?:@(?P<code>[a-z0-9]+))?")
_CONTENT = ("kind", "title", "body", "agent", "task", "repos", "refs", "historical")
_HISTORY_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_HISTORY_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


@dataclass(frozen=True)
class Day:
    """A date, and the zone code of one of its files when the caller named it."""

    date: str
    code: str | None = None


@dataclass(frozen=True)
class Citation:
    """An entry named by its day and number."""

    day: Day
    number: int


@dataclass
class DayFile:
    """One loaded day file."""

    path: Path
    data: dict[str, Any]

    @property
    def date(self) -> str:
        """Return the file's date, its log identifier."""
        return self.data["meta"]["id"]

    def cite(self, number: int, full: bool) -> str:
        """Return the citation of entry number in this file, in the full form when full is set."""
        return f"{self.date}@{code_of(self.path)}:{number}" if full else f"{self.date}:{number}"

    def entry(self, number: int) -> dict[str, Any] | None:
        """Return the entry with id number, or None."""
        return next((entry for entry in self.data["entries"] if entry["id"] == number), None)


def parse_day(text: str, today: str) -> Day:
    """Return the day text names: YYYY-MM-DD, today, or yesterday, with an optional @code."""
    match = _DAY.fullmatch(text.strip().lower())
    if match is None:
        raise ArgumentError(f"invalid date {text!r}: use YYYY-MM-DD, today, or yesterday")
    value = match["date"]
    if value == "today":
        value = today
    elif value == "yesterday":
        value = (Date.fromisoformat(today) - timedelta(days=1)).isoformat()
    else:
        _real_date(value, text)
    return Day(value, match["code"])


def _real_date(value: str, text: str) -> None:
    try:
        Date.fromisoformat(value)
    except ValueError as error:
        raise ArgumentError(f"invalid date {text!r}: {error}") from error


def parse_history_date(text: str) -> str:
    """Return the YYYY-MM-DD date add-history names; raise ArgumentError for any other text."""
    value = text.strip()
    try:
        if _HISTORY_DATE.fullmatch(value) is None:
            raise ValueError("not in the form YYYY-MM-DD")
        Date.fromisoformat(value)
    except ValueError as error:
        raise ArgumentError(f"invalid date {text!r}: {error}; use YYYY-MM-DD") from error
    return value


def parse_history_time(text: str) -> str:
    """Return the HH:MM time add-history --time names; raise ArgumentError for any other text."""
    value = text.strip()
    if _HISTORY_TIME.fullmatch(value) is None:
        raise ArgumentError(f"argument --time: invalid time {text!r}; use HH:MM, 24-hour")
    return value


def parse_citation(text: str, default: Day) -> Citation:
    """Return the entry text cites: <date>:<n>, <date>@<code>:<n>, or a bare number on the default day."""
    match = _CITATION.fullmatch(text.strip().lower())
    if match is None or int(match["number"]) < 1:
        raise ArgumentError(f"invalid entry citation {text!r}: use a number, <date>:<number>, "
                            "or <date>@<code>:<number>")
    if match["date"] is None:
        return Citation(default, int(match["number"]))
    _real_date(match["date"], text)
    return Citation(Day(match["date"], match["code"]), int(match["number"]))


def check_range(first: str, last: str) -> None:
    """Raise ArgumentError when the range ends before it starts."""
    if last < first:
        raise ArgumentError(f"--from {first} is after --to {last}")


def find(files: list[DayFile], citation: Citation, text: str) -> DayFile:
    """Return the one file of the cited day holding the cited entry; raise WorkLogError when none or several do."""
    matches = [day for day in files if day.entry(citation.number) is not None
               and (citation.day.code is None or code_of(day.path) == citation.day.code)]
    if not matches:
        raise WorkLogError(f"no entry {text}")
    if len(matches) > 1:
        forms = ", ".join(day.cite(citation.number, True) for day in matches)
        raise WorkLogError(f"entry {text} is in more than one file; cite one of {forms}")
    return matches[0]


@dataclass
class NewEntry:
    """What add records; agent is already resolved."""

    kind: str
    title: str
    body: str | None = None
    agent: str | None = None
    task: str | None = None
    repos: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    key: str | None = None
    recorded_at: str | None = None

    def content(self) -> dict[str, Any]:
        """Return the entry's keys that are set, in schema order, without id and created."""
        values = {"key": self.key, "kind": self.kind, "title": self.title, "body": self.body, "agent": self.agent,
                  "task": self.task, "repos": self.repos or None, "refs": self.refs or None}
        found = {name: value for name, value in values.items() if value is not None}
        return {**found, "historical": True} if self.recorded_at is not None else found


def add(day: DayFile, new: NewEntry, created: str) -> tuple[dict[str, Any], bool]:
    """Add new to day unless it repeats an entry; return the entry and whether it was created."""
    content = new.content()
    for entry in day.data["entries"]:
        if new.key is not None and entry.get("key") == new.key:
            return entry, False
        if new.key is None and "key" not in entry and all(entry.get(name) == content.get(name) for name in _CONTENT):
            return entry, False
    meta = day.data["meta"]
    meta["last_entry"] += 1
    entry = {"id": meta["last_entry"], **content, "created": created}
    if new.recorded_at is not None:
        entry["recorded_at"] = new.recorded_at
    day.data["entries"].append(entry)
    return entry, True


def append(entry: dict[str, Any], by: str, text: str, kind: str | None, at: str) -> dict[str, Any]:
    """Add one item to the entry's appends; raise WorkLogError when the clock is behind the entry's last time."""
    last = entry["appends"][-1]["at"] if entry.get("appends") else entry["created"]
    if instant(at) < instant(last):
        raise WorkLogError(f"the clock, {at}, is behind the entry's last time, {last}; nothing was appended")
    item = {"at": at, "by": by, **({"kind": kind} if kind else {}), "text": text}
    entry.setdefault("appends", []).append(item)
    return item


def remove(day: DayFile, numbers: list[int]) -> None:
    """Remove the entries numbered numbers, leaving meta.last_entry as it was."""
    day.data["entries"] = [entry for entry in day.data["entries"] if entry["id"] not in numbers]


@dataclass(frozen=True)
class Filters:
    """The list and export filters."""

    agent: str | None = None
    task: str | None = None
    repo: str | None = None
    kind: str | None = None
    append_kind: str | None = None
    search: text_search.Matcher | None = None
    limit: int | None = None

    def matches(self, entry: dict[str, Any]) -> bool:
        """Return whether entry passes every filter that is set."""
        appends = entry.get("appends", [])
        checks = (
            (self.agent, lambda: (entry.get("agent") or "").casefold() == self.agent.casefold()),
            (self.task, lambda: entry.get("task") == self.task),
            (self.repo, lambda: self.repo in entry.get("repos", [])),
            (self.kind, lambda: entry["kind"] == self.kind),
            (self.append_kind, lambda: any(item.get("kind") == self.append_kind for item in appends)),
            (self.search, lambda: self.search.accepts(_searchable(entry))),
        )
        return all(wanted is None or check() for wanted, check in checks)


def _searchable(entry: dict[str, Any]) -> str:
    texts = [entry["title"], entry.get("body", ""), *(item["text"] for item in entry.get("appends", []))]
    return "\n".join(texts)


def select(days: list[DayFile], filters: Filters) -> list[tuple[DayFile, dict[str, Any]]]:
    """Return the matching entries of days, oldest first, keeping the newest filters.limit."""
    found = [(day, entry) for day in days for entry in day.data["entries"] if filters.matches(entry)]
    found.sort(key=lambda pair: instant(pair[1]["created"]))
    return found[-filters.limit:] if filters.limit else found


def summary(day: DayFile, entry: dict[str, Any], full: bool) -> dict[str, Any]:
    """Return the list summary of one entry."""
    appends = entry.get("appends", [])
    result = {"citation": day.cite(entry["id"], full), "kind": entry["kind"], "title": entry["title"]}
    result.update({name: entry[name] for name in ("agent", "task") if name in entry})
    result.update({"created": entry["created"], "changed_at": appends[-1]["at"] if appends else entry["created"],
                   "timezone": day.data["meta"]["timezone"], "appends": len(appends)})
    result.update({name: entry[name] for name in ("historical", "recorded_at") if name in entry})
    return result
