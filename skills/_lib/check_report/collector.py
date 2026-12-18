"""The error collector and the one summary line format.

Output ends with the errors, then one summary line, so that `tail -n <error lines + 1>` shows every error:

    Summary: <errors> errors in <checks> checks; <lines> error lines above

The words are always plural.
The exit status is 0 without errors and 1 with any.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TextIO

SUMMARY = "Summary: {errors} errors in {checks} checks; {lines} error lines above"
UNNAMED = "(unnamed)"


@dataclass
class _Entry:
    check: str
    lines: list[str]


class Collector:
    """Collect errors and warnings, then print them once in finish()."""

    def __init__(self) -> None:
        self._errors: list[_Entry] = []
        self._warnings: list[str] = []

    def error(self, message: str, check: str = "") -> None:
        """Record one error; every non-empty line of a multi-line message counts."""
        lines = [line.rstrip() for line in message.splitlines() if line.strip()]
        if lines:
            self._errors.append(_Entry(check or UNNAMED, lines))

    def warning(self, message: str) -> None:
        """Record a warning; it prints before the errors and never counts."""
        self._warnings.append(message.strip())

    @property
    def error_lines(self) -> int:
        """The number of lines finish() prints for errors."""
        return sum(len(entry.lines) for entry in self._errors)

    def finish(self, out: TextIO | None = None) -> int:
        """Print warnings, every error line once, and the summary; return the exit status."""
        out = out or sys.stdout
        for warning in self._warnings:
            print(f"warning: {warning}", file=out)
        for entry in self._errors:
            first, *rest = entry.lines
            print(f"error: [{entry.check}] {first}", file=out)
            for line in rest:
                print(f"  {line}", file=out)
        checks = len({entry.check for entry in self._errors})
        print(SUMMARY.format(errors=len(self._errors), checks=checks, lines=self.error_lines), file=out)
        return 1 if self._errors else 0
