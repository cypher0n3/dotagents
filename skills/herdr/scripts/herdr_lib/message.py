"""Message formatting and validation."""

from __future__ import annotations

import re
from typing import TextIO

from . import cli_tolerance
from .errors import SendError
from .exit_codes import EXIT_INVALID_INPUT, EXIT_USAGE_ERROR

# The fleet-monitor daemon's reserved name and WAKE prefix identify its pings (spec: Fleet Monitor Daemon).
FLEET_MONITOR_NAME = "fleet-monitor"
# Kinds whose herdr agent prompt is verified to deliver a multi-line message as one bracketed paste.
MULTI_LINE_KINDS = frozenset({"claude", "pi", "codex"})
# A later line that could pose as a sender's header (spec: Safe-Send Integration).
HEADER_LOOKALIKE = re.compile(r"\s*\[(agent|operator)", re.IGNORECASE)
# A slash command needs a command token; its free arguments arrive unlabelled.
SLASH_COMMAND = re.compile(r"/[A-Za-z][\w:.-]*( .*)?")


class MessageError(SendError):
    """Message validation error."""


def validate_message(text: str) -> str:
    """Return text stripped of surrounding whitespace; refuse empty text and non-printable characters."""
    stripped = text.strip()

    if not stripped:
        reason = "Message is only whitespace" if text else "Message text is empty"
        raise MessageError(EXIT_INVALID_INPUT, reason)

    for c in text:
        if not c.isprintable() and c not in " \t\n\r":
            raise MessageError(EXIT_INVALID_INPUT, "Message contains non-printable characters")

    return stripped


def fit_line_breaks(text: str, multi_line: bool, stream: TextIO) -> str:
    """Return text ready for its delivery path, reporting each fix on stream (spec: Safe-Send Integration).

    A carriage return becomes a line feed on every path. A path that keeps line breaks refuses a later line that
    imitates a message header; any other path folds the line breaks into one line.
    """
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    if unified != text:
        cli_tolerance.note_fix(stream, "read carriage returns in --text as line feeds")
    if multi_line:
        for number, line in enumerate(unified.split("\n")[1:], start=2):
            if HEADER_LOOKALIKE.match(line):
                raise MessageError(EXIT_USAGE_ERROR, f"line {number} of the message starts like a message header "
                                                     "([agent or [operator); only the first line holds the header")
        return unified
    folded = cli_tolerance.fold_breaks(unified)
    if folded != unified:
        cli_tolerance.note_fix(stream, 'folded line breaks in --text into " / "')
    return folded


def _headerless(text: str) -> str:
    """Allow no header only for a command-first slash command."""
    line = text.removesuffix("\n")
    if SLASH_COMMAND.fullmatch(line):
        return line
    raise MessageError(
        EXIT_USAGE_ERROR,
        "--no-header accepts only a slash command: '/' then a command name, then optional arguments, "
        "such as '/name builder'",
    )


def format_message(
    text: str,
    from_name: str | None,
    own_pane: str | None,
    reply: bool,
    no_header: bool,
    *,
    external: bool = False,
    role: str | None = None,
) -> str:
    """Format message with optional header; an external caller has no pane to name."""
    if no_header:
        return _headerless(text)

    if external and from_name:
        origin = "ext"
    elif from_name and own_pane:
        origin = own_pane
    else:
        raise MessageError(
            EXIT_INVALID_INPUT,
            "--from and HERDR_PANE_ID are required unless --no-header is given"
        )

    if from_name.count("@") != 1 or not all(from_name.split("@")):
        raise MessageError(EXIT_USAGE_ERROR, "header requires resolved NAME@FLEET; pass --from NAME@FLEET")
    if role is not None and not role.isprintable():
        raise MessageError(EXIT_USAGE_ERROR, "configured role must be printable on one header line")
    reply_str = ", reply wanted" if reply else ""
    job = f" ({role})" if role else ""
    return f"[agent {from_name}{job}@{origin}, not operator{reply_str}] {text}"
