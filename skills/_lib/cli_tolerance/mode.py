"""The pass a batch runs a tool in: "capture" hands back the parser unused, "check" stops after the argument checks.

batch.py sets it; the parser and the note writers read it (docs/specs/cli-tolerance.md, Running a Batch).
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar

MODE: ContextVar[str] = ContextVar("cli_tolerance_mode", default="")


@contextlib.contextmanager
def parse_mode(mode: str) -> Iterator[None]:
    """Make parse capture the parser or only check the vector while the block runs."""
    token = MODE.set(mode)
    try:
        yield
    finally:
        MODE.reset(token)


def in_check_pass() -> bool:
    """Return whether the tool runs in a batch's check pass, where it writes no note."""
    return MODE.get() == "check"
