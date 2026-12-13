"""Tolerant command lines for the skill CLIs, standard library only.

docs/specs/cli-tolerance.md describes the contract: switches in any position, closed synonym tables,
case-insensitive choices and letters, common timestamp forms, derived defaults reported on standard error,
and a corrected example on every usage error.
"""

from __future__ import annotations

from .parser import TolerantParser, parse
from .values import fold_choice, fold_letter, note_default, parse_timestamp

__all__ = ["TolerantParser", "fold_choice", "fold_letter", "note_default", "parse", "parse_timestamp"]
