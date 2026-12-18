"""Tolerant command lines for the skill CLIs, standard library only.

docs/specs/cli-tolerance.md describes the contract: switches in any position, closed synonym tables,
case-insensitive choices and letters, common timestamp forms, derived defaults reported on standard error,
a corrected example on every usage error,
and command input from a YAML or JSON document.
"""

from __future__ import annotations

from .batch import run_with_input
from .errors import ToolError
from .messages import MessageSwitches, stdin_message
from .parser import TolerantParser, arguments_checked, parse
from .values import (fold_breaks, fold_choice, fold_letter, note_default, note_fix, parse_timestamp,
                     read_escaped_breaks)

__all__ = ["MessageSwitches", "TolerantParser", "ToolError", "arguments_checked", "fold_breaks", "fold_choice",
           "fold_letter", "note_default", "note_fix", "parse", "parse_timestamp", "read_escaped_breaks",
           "run_with_input", "stdin_message"]
