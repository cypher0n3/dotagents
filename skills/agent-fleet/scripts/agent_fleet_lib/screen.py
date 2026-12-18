"""Reading a pane's screen for the wake preconditions: the input box, compacting, and the stall hash.

The input-box reading applies the herdr skill's TUI profiles (its assets/tui-profiles.json) through the
safe-send gate's own herdr_lib.checks, so the daemon and the gate agree on what an empty box is; the gate still
decides every send.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from . import herdr_checks, herdr_errors


@dataclass(frozen=True)
class InputBox:
    """What the captain's input box holds: empty, a draft, or unverifiable (with the reason)."""

    empty: bool
    draft: str = ""
    unverified: str = ""


def read_input_box(lines: list[str], profile: dict | None) -> InputBox:
    """Classify the input box of a visible screen, plain or read with --ansi, with a TUI profile.

    No profile is unverifiable.
    """
    if not profile:
        return InputBox(empty=False, unverified="no_profile")
    lines = herdr_checks.screen_lines("\n".join(lines), profile)
    try:
        region = herdr_checks.input_region(lines, profile)
    except herdr_errors.SendError:
        return InputBox(empty=False, unverified="no_input_frame")
    typed = [line.strip() for line in herdr_checks.unknown_lines(region, profile)]
    if not typed:
        return InputBox(empty=True)
    if herdr_checks.is_reflow_tail(typed, profile):
        return InputBox(empty=False, unverified="reflowing")
    return InputBox(empty=False, draft="\n".join(typed))


def is_compacting(tail: list[str], pattern: str) -> bool | None:
    """Return whether the kind's compacting regex matches the tail, or None when the kind has no pattern."""
    if not pattern:
        return None
    regex = re.compile(pattern)
    return any(regex.search(line) for line in tail)


def strip_self_updating(lines: list[str], patterns: list[str]) -> list[str]:
    """Remove each stall_ignore match from every line and drop lines left blank."""
    compiled = [re.compile(pattern) for pattern in patterns]
    kept = []
    for line in lines:
        for regex in compiled:
            line = regex.sub("", line)
        if line.strip():
            kept.append(line.rstrip())
    return kept


def stall_hash(tail: list[str], patterns: list[str]) -> str:
    """Return the hash of the tail after removing self-updating text; no patterns hashes the raw tail."""
    text = "\n".join(strip_self_updating(tail, patterns) if patterns else tail)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def draft_hash(draft: str) -> str:
    """Return a short stable hash of an input draft, used to tell one stuck draft from another."""
    return hashlib.sha256(draft.encode("utf-8")).hexdigest()[:12]
