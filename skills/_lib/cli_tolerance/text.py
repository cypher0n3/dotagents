"""Free-text repair: odd space, invisible, and line-separator characters are read as what they mean."""

from __future__ import annotations

import unicodedata
from typing import TextIO

from .values import note_fix

_KEPT_CONTROLS = " \t\n\r"
_LINE_SEPARATORS = "\u2028\u2029"
# Zero-width and format characters with no visible effect, and the fillers that render blank.
_INVISIBLE = "\u200b\u200c\u200d\u200e\u200f\u2060\u00ad\u034f\u115f\u3164\ufeff"


def clean_text(value: str, stream: TextIO, what: str) -> str:
    """Return value with each space separator read as a space, each invisible character dropped, and each line or
    paragraph separator read as a line feed, reporting each kind of fix once with `note_fix`.

    Raises ValueError naming the character and its offset for any other character that is not printable, such as a
    C0 or C1 control character, ESC, or bidi override, since such a character can drive a terminal (spec:
    cli-tolerance.md, Free-Text Characters).
    """
    out: list[str] = []
    fixes: dict[str, str] = {}
    for offset, char in enumerate(value):
        if char in _LINE_SEPARATORS:
            out.append("\n")
            fixes["lines"] = f"read line and paragraph separators in {what} as line breaks"
        elif char in _INVISIBLE:
            fixes["invisible"] = f"dropped invisible characters from {what}"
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
