"""Find a seat whose herdr agent name is gone by a case-insensitive name, tab label, or terminal title.

Spec: Escalation Ladder, Captain Lookup Fallback (R-FLEET-049).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from .herdr import Herdr, HerdrUnavailable, Seat

AGENT_NAME = "agent name ignoring case"
TAB_LABEL = "tab label"
TERMINAL_TITLE = "terminal title"
CAPTAIN_SOURCES = (AGENT_NAME, TAB_LABEL, TERMINAL_TITLE)
WATCH_SOURCES = (TAB_LABEL, TERMINAL_TITLE)
# pi titles a named session `<app title> - <session name> - <cwd basename>`.
PI_SEPARATOR = " - "
# Leading spinner glyphs stripped from a title: Braille patterns, quadrant circles, dingbat asterisks and stars,
# and the middle dot, with the whitespace between them.
SPINNER_RANGES = ((0x2800, 0x28FF), (0x25D0, 0x25D3), (0x2722, 0x273D), (0x00B7, 0x00B7))


@dataclass
class TabLabels:
    """`herdr tab list` labels by tab_id, read at most once per tick; an unreadable list reads as no labels."""

    herdr: Herdr
    labels: dict[str, str] | None = field(default=None)
    error: str = ""

    def get(self, tab_id: str) -> str:
        if self.labels is None:
            try:
                self.labels = self.herdr.tab_labels()
            except HerdrUnavailable as failure:
                self.labels, self.error = {}, str(failure)
        return self.labels.get(tab_id, "")


@dataclass(frozen=True)
class Match:
    """The seats that matched in the first source that matched any seat; no source means no seats."""

    source: str
    seats: list[Seat]


def _spinner_or_space(char: str) -> bool:
    return char.isspace() or any(low <= ord(char) <= high for low, high in SPINNER_RANGES)


def strip_title(title: str) -> str:
    """Return the title without control characters and without its leading spinner glyphs."""
    text = "".join(char for char in title if unicodedata.category(char) != "Cc")
    start = 0
    while start < len(text) and _spinner_or_space(text[start]):
        start += 1
    return text[start:]


def title_values(seat: Seat) -> set[str]:
    """Return the stripped terminal title, plus the session name segment of a pi seat's title when it has one."""
    title = strip_title(seat.title)
    values = {title}
    parts = title.split(PI_SEPARATOR)
    if seat.kind == "pi" and len(parts) >= 3:
        values.add(PI_SEPARATOR.join(parts[1:-1]))
    return values


def _values(seat: Seat, source: str, tabs: TabLabels) -> set[str]:
    if source == AGENT_NAME:
        return {seat.name}
    if source == TAB_LABEL:
        return {tabs.get(seat.tab)} if seat.tab else set()
    return title_values(seat)


def match(seats: list[Seat], name: str, sources: tuple[str, ...], tabs: TabLabels) -> Match:
    """Return the matches of name, ignoring case, in the first of sources that matches any seat."""
    wanted = name.casefold()
    for source in sources:
        hits = [seat for seat in seats if wanted in {value.casefold() for value in _values(seat, source, tabs)}]
        if hits:
            return Match(source, hits)
    return Match("", [])


def rename_remedy(pane: str, name: str, rename_ok: bool) -> str:
    """Return the fix for a pane that should carry name: herdr agent rename, else a restart under the name."""
    if rename_ok:
        return f"run herdr agent rename {pane} {name}"
    return f"restart the agent in pane {pane} under the name {name}"


def rename_fix(name: str, found: Match, rename_ok: bool) -> str:
    """Return the fix for a watched name: the remedy for one matching pane, else a find-the-pane request."""
    if len(found.seats) == 1:
        return f"fix for {name}: {rename_remedy(found.seats[0].pane, name, rename_ok)}"
    return (f"fix for {name}: find its pane and {rename_remedy('<pane>', name, rename_ok)}, or update the watch list"
            " with fleet-monitor-policy watch")
