"""Tolerant command lines for the skill CLIs, standard library only.

docs/specs/cli-tolerance.md describes the contract: switches in any position, closed synonym tables,
case-insensitive choices and letters, common timestamp forms, derived defaults reported on standard error,
a corrected example on every usage error,
command input from a YAML or JSON document, and agent-friendly output in the output module.
"""

from __future__ import annotations

from . import output
from .batch import run_with_input
from .errors import ToolError, UsageError, report_tool_error
from .messages import MessageSwitches, stdin_message
from .parser import TolerantParser, arguments_checked, parse
from .text import clean_text
from .values import (correct_choice, fold_breaks, fold_choice, fold_letter, normalise_past_timestamp,
                     normalise_timestamp, note_default, note_fix, parse_timestamp, read_escaped_breaks,
                     takes_mapping)

__all__ = ["MessageSwitches", "TolerantParser", "ToolError", "UsageError", "arguments_checked", "clean_text",
           "correct_choice", "fold_breaks", "fold_choice", "fold_letter", "normalise_past_timestamp",
           "normalise_timestamp", "note_default", "note_fix", "output", "parse", "parse_timestamp",
           "read_escaped_breaks", "report_tool_error", "run_with_input", "stdin_message", "takes_mapping"]
