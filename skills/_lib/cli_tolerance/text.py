"""Free-text repair: odd space, zero-width, and line-separator characters are read as what they mean."""

from __future__ import annotations

import unicodedata
from typing import TextIO

from .values import note_fix

_KEPT_CONTROLS = " \t\n\r"
_LINE_SEPARATORS = "\u2028\u2029"
_ZERO_WIDTH = "\u200b\u200c\u200d\ufeff"


def clean_text(value: str, stream: TextIO, what: str) -> str:
    """Return value with each space separator read as a space, each zero-width character dropped, and each line or
    paragraph separator read as a line feed, reporting each kind of fix once with `note_fix`.

    Raises ValueError naming the character and its offset for any other character that is not printable, such as a
    C0 or C1 control character or ESC, since such a character can drive a terminal (spec: cli-tolerance.md,
    Free-Text Characters).
    """
    out: list[str] = []
    fixes: dict[str, str] = {}
    for offset, char in enumerate(value):
        if char in _LINE_SEPARATORS:
            out.append("\n")
            fixes["lines"] = f"read line and paragraph separators in {what} as line breaks"
        elif char in _ZERO_WIDTH:
            fixes["zero"] = f"dropped zero-width characters from {what}"
        elif char != " " and unicodedata.category(char) == "Zs":
            out.append(" ")
            fixes["space"] = f"read non-breaking and other space characters in {what} as spaces"
        elif char.isprintable() or char in _KEPT_CONTROLS:
            out.append(char)
        else:
            raise ValueError(f"{what} holds a control or non-printable character U+{ord(char):04X} at "
                             f"offset {offset}; remove it and send again")
    for fix in fixes.values():
        note_fix(stream, fix)
    return "".join(out)
