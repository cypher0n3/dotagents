"""The base of every tool's own errors, so a batch records an operation's failure instead of losing its result."""

from __future__ import annotations

import sys
from typing import Any


class ToolError(Exception):
    """A failure a tool raises; each tool's own error classes derive from this one (docs/specs/cli-tolerance.md)."""

    # What the command line writes before the message; a tool whose spec pins another lead-in sets its own.
    label = "Error"


class UsageError(ToolError):
    """An argument the command line reports as a usage error with a corrected example, exiting 1.

    fix, when given, is a switch and the value the corrected example puts in place of the one given.
    """

    def __init__(self, message: str, fix: tuple[str, str] | None = None) -> None:
        super().__init__(message)
        self.fix = fix


def report_tool_error(parser: Any, error: ToolError) -> int:
    """Report error and return exit code 1: a UsageError through parser.error, else `<label>: <message>` on stderr."""
    if isinstance(error, UsageError):
        if error.fix is not None:
            switch, value = error.fix
            index = max(i for i, word in enumerate(parser.vector) if word == switch)
            parser.vector[index + 1] = value
        parser.error(str(error), 1)
    print(f"{error.label}: {error}", file=sys.stderr)
    return 1
