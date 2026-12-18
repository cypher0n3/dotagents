"""The message a tool takes on standard input, as herdr_send.py does: declared by the tool, read by the helper.

docs/specs/cli-tolerance.md, Command Input, Message on Standard Input, is the contract.
"""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TextIO

_HELD: ContextVar[str | None] = ContextVar("cli_tolerance_message", default=None)


@dataclass(frozen=True)
class MessageSwitches:
    """A tool's message switches: the one that takes the text, the one that reads standard input, and the others,
    such as a message file, any of which gives the message."""

    text: str
    stdin: str
    others: tuple[str, ...] = ()

    def all(self) -> tuple[str, ...]:
        return (self.text, self.stdin, *self.others)


def stdin_message(stream: TextIO | None = None) -> str:
    """Return the message read from standard input: the text the helper already read, else the whole stream."""
    held = _HELD.get()
    if held is not None:
        return held
    return (sys.stdin if stream is None else stream).read()


@contextlib.contextmanager
def holding(text: str) -> Iterator[None]:
    """Make stdin_message return text while the block runs."""
    token = _HELD.set(text)
    try:
        yield
    finally:
        _HELD.reset(token)
