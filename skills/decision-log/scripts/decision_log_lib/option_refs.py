"""Option references and option texts, as docs/specs/decision-log.md (Option References) orders.

Every function here works on plain values and appends each fix it makes to a notes list, without I/O.
"""

from __future__ import annotations

import re
from typing import Any

from .errors import ArgumentError

# One leading letter prefix: (b), b) b. b: b-, or the word option before either or before a bare letter.
_PREFIX = re.compile(r"(?:option\s+)?(?:\((?P<paren>[a-z])\)|(?P<mark>[a-z])[).:-](?=\s|$))"
                     r"|option\s+(?P<bare>[a-z])(?=\s|$)", re.ASCII | re.IGNORECASE)


def split_prefix(value: str) -> tuple[str | None, str]:
    """Return the letter of value's prefix, or None, and the trimmed text after it."""
    trimmed = value.strip()
    match = _PREFIX.match(trimmed)
    if match is None:
        return None, trimmed
    letter = match["paren"] or match["mark"] or match["bare"]
    return letter.upper(), trimmed[match.end():].strip()


def parse_reference(value: str) -> tuple[str | None, str]:
    """Return (letter, "") when value names a letter, else (None, the text after any prefix)."""
    letter, text = split_prefix(value)
    trimmed = value.strip()
    if letter is not None and not text:
        return letter, ""
    if len(trimmed) == 1 and trimmed.isascii() and trimmed.isalpha():
        return trimmed.upper(), ""
    return None, text


def resolve(options: list[dict[str, Any]], value: str, switch: str, notes: list[str]) -> str | None:
    """Return the ID of the option value names, or None for a text that names none.

    A letter the card lacks, and a text equal to several options, are usage errors.
    """
    letter, text = parse_reference(value)
    if letter is not None:
        if letter not in {option["id"] for option in options}:
            raise unknown_option(options, value, switch)
        found: str | None = letter
    else:
        found = _match_text(options, text, value, switch)
    if found is not None and found != value:
        notes.append(f"read {value} as option {found}")
    return found


def unknown_option(options: list[dict[str, Any]], value: str, switch: str) -> ArgumentError:
    """Return the usage error for a reference that names none of the card's options, listing them."""
    listed = ", ".join(f"{option['id']} ({option['text']})" for option in options) or "none"
    return ArgumentError(f"argument {switch}: {value!r} names none of the card's options; options are {listed}",
                         fix=(switch, options[0]["id"]) if options else None)


def _match_text(options: list[dict[str, Any]], text: str, value: str, switch: str) -> str | None:
    wanted = text.casefold()
    found = [option for option in options if option["text"].strip().casefold() == wanted]
    if len(found) > 1:
        names = ", ".join(f"{option['id']} ({option['text']})" for option in found)
        raise ArgumentError(f"argument {switch}: invalid option {value!r}: it matches {names}; give one letter")
    return str(found[0]["id"]) if found else None


def clean_texts(texts: list[str], notes: list[str]) -> list[str]:
    """Strip a letter prefix from each option text and collapse texts equal ignoring case into the first."""
    kept: dict[str, str] = {}
    for given in texts:
        letter, rest = split_prefix(given)
        text = rest if letter is not None and rest else given
        if text != given:
            notes.append(f"read option {given} as {text}")
        key = text.strip().casefold()
        if key in kept:
            notes.append(f"collapsed option {given} into {kept[key]}")
            continue
        kept[key] = text
    return list(kept.values())
