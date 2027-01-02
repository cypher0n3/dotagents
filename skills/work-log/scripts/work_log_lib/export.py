"""Render entries as a Markdown section: a heading per entry, lists, one sentence per line."""

from __future__ import annotations

import re
from typing import Any

from .entries import DayFile

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[`])")


def _item(label: str, text: str, indent: int = 0) -> list[str]:
    """Return `- label: text`, continuing each further sentence on its own indented line."""
    first, *rest = _SENTENCE_END.split(" ".join(text.split()))
    pad = " " * indent
    return [f"{pad}- {label}: {first}", *(f"{pad}  {sentence}" for sentence in rest)]


def export(chosen: list[tuple[DayFile, dict[str, Any]]], full: set[str]) -> str:
    """Return the Markdown section for the chosen entries, in order; full lists dates cited in the full form."""
    lines = ["## Work Log", ""]
    if not chosen:
        return "\n".join([*lines, "No entries match.", ""])
    for day, entry in chosen:
        citation = day.cite(entry["id"], day.date in full)
        lines += [f"### {citation} {' '.join(entry['title'].split())}", "", *_entry_lines(day, entry), ""]
    return "\n".join(lines)


def _entry_lines(day: DayFile, entry: dict[str, Any]) -> list[str]:
    lines = [f"- Kind: {entry['kind']}", f"- Created: {entry['created']} ({day.data['meta']['timezone']})"]
    if entry.get("historical"):
        lines.append(f"- Historical: recorded {entry['recorded_at']}")
    lines += [f"- {label}: {entry[name]}" for name, label in (("agent", "Agent"), ("task", "Task")) if name in entry]
    lines += [f"- {label}: {', '.join(entry[name])}" for name, label in (("repos", "Repos"), ("refs", "Refs"))
              if name in entry]
    if "body" in entry:
        lines += _item("Body", entry["body"])
    if entry.get("appends"):
        lines.append("- Appends, oldest first:")
        for item in entry["appends"]:
            kind = f", {item['kind']}" if "kind" in item else ""
            by = f", {item['by']}" if "by" in item else ""
            lines += _item(f"{item['at']}{by}{kind}", item["text"], indent=2)
    return lines
