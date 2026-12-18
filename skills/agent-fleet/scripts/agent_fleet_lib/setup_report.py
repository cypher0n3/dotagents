"""Items, setup steps, and the report of the fleet setup check (spec: docs/specs/fleet-setup-check.md)."""

from __future__ import annotations

import importlib
import io
from dataclasses import dataclass, field

from . import cli_tolerance
from .yamlio import dump_yaml

# The package import put skills/_lib on sys.path.
check_report = importlib.import_module("check_report")

PRESENT, MISSING, WRONG, INFO = "present", "missing", "wrong", "info"
FINDINGS = (MISSING, WRONG)


def step(why: str, question: str, *options: str, recommended: str = "A") -> dict:
    """Return a setup step: why it matters, the suggested question, and lettered options with one recommended."""
    letters = [_letter(index) for index in range(len(options))]
    return {"why": why, "question": question, "options": {
        letter: f"{text} (recommended)" if letter == recommended else text for letter, text in zip(letters, options)}}


def _letter(index: int) -> str:
    """Return an alphabetic option label without truncating the role catalog."""
    prefix, digit = divmod(index, 26)
    return (_letter(prefix - 1) if prefix else "") + chr(ord("A") + digit)


@dataclass
class Report:
    """Every item the check found, in area order, and the notes of each safe fix."""

    items: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def add(self, area: str, item_id: str, status: str, detail: str, setup_step: dict | None = None) -> None:
        """Record one item; a step is kept only on a finding."""
        entry = {"area": area, "id": item_id, "status": status, "detail": detail}
        if status in FINDINGS:
            entry["step"] = setup_step or step(
                f"Fleet setup cannot be completed while this {area} problem remains.",
                f"Fix this {area} setup problem now?",
                "Review and fix the reported problem", "Leave it for now")
        self.items.append(entry)

    def has_findings(self) -> bool:
        """Return whether any item is missing or wrong."""
        return any(entry["status"] in FINDINGS for entry in self.items)

    def write(self, header: dict, show_all: bool) -> str:
        """Return the YAML document, one error line per finding, and the summary line.

        Findings come first; the fine items are counted, and listed after the findings only with show_all.
        """
        items, fine = cli_tolerance.output.triage(self.items, lambda entry: entry["status"] in FINDINGS,
                                                  lambda entry: entry["status"], show_all)
        document = {**header, "items": items}
        if fine:
            document["fine"] = fine
        if self.notes:
            document["notes"] = self.notes
        collector = check_report.Collector()
        for entry in self.items:
            if entry["status"] in FINDINGS:
                collector.error(f"{entry['id']}: {entry['detail']}", check=entry["area"])
        block = io.StringIO()
        collector.finish(block)
        *errors, last = block.getvalue().splitlines()
        hidden = 0 if show_all else sum(fine.values())
        line = cli_tolerance.output.summary(last.removeprefix("Summary: "), hidden)
        return dump_yaml(document) + "".join(f"{error}\n" for error in errors) + f"{line}\n"
