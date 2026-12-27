"""Matching an item, ranking the hits, and shaping them for output.

Spec: docs/specs/fleet-search.md.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import text_search
from .search_items import BODY, Item

# What an open item's rank gains, counted as this many extra matches.
OPEN_BOOST = 2
# The rank tier of an item chosen by -v, which matched nowhere.
UNMATCHED = BODY + 1


@dataclass(frozen=True)
class Hit:
    """An item the search chose: its fleet, the best tier it matched in, its match count, and the lines it matched."""

    fleet: str
    item: Item
    tier: int
    matches: int
    fields: list[str]
    lines: list[str]

    def sort_key(self) -> tuple:
        """Return the rank key: best tier, then more matches with an open boost, then newest, undated last."""
        score = self.matches + (OPEN_BOOST if self.item.open else 0)
        when = self.item.when
        return (self.tier, -score, when is None, -when.timestamp() if when else 0.0,
                self.fleet, self.item.source, str(self.item.path), self.item.ref)


def examine(matcher: text_search.Matcher, fleet: str, item: Item, context: int) -> Hit | None:
    """Return the hit item makes, or None when the search does not choose it.

    The search chooses an item when one of its parts matches; with -v, when none does.
    """
    tier, matches, fields, lines = UNMATCHED, 0, [], []
    for part in item.parts:
        found = len(matcher.find(part.text))
        if not found:
            continue
        tier, matches = min(tier, part.tier), matches + found
        fields.append(part.name)
        lines.extend(_render_line(part.name, line) for line in matcher.lines(part.text, context))
    if bool(matches) == matcher.options.invert:
        return None
    return Hit(fleet, item, UNMATCHED if matcher.options.invert else tier, matches, list(dict.fromkeys(fields)), lines)


def _render_line(name: str, line: text_search.Line) -> str:
    """Return `field:number: text` for a matched line and `field:number- text` for a context line, as rg shows them."""
    return f"{name}:{line.number}{':' if line.matched else '-'} {line.text}"


def ranked(hits: list[Hit]) -> list[Hit]:
    """Return hits in rank order."""
    return sorted(hits, key=Hit.sort_key)


def card(hit: Hit) -> dict:
    """Return the full hit as printed: where it is, what matched, and the whole item card."""
    shown: dict = {"fleet": hit.fleet, "source": hit.item.source, "file": str(hit.item.path), "id": hit.item.ref}
    shown.update(hit.item.extra)
    shown["matches"] = hit.matches
    if hit.fields:
        shown["matched_in"] = hit.fields
        shown["matched_lines"] = hit.lines
    shown["card"] = hit.item.card
    return shown
