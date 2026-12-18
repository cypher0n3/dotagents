"""Steer a delivered message into the target's running turn, per the TUI profile's steer method.

See references/safe-send.md, Steering. The text itself is always sent once, by the caller; this module
only decides and performs the one extra Enter that `enter_then_enter` allows, and never a third.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from .checks import check_lines_empty, input_region, load_profiles, read_visible_screen
from .errors import SendError
from .runner import HerdrRunner

STEER_METHODS = ("enter", "enter_then_enter", "setting", "none_verified")
# Screen reads after the send, waiting for the TUI to draw the queued row.
CONFIRM_READS = 3
CONFIRM_DELAY_S = 0.5
# The queued rows must show within this many rows above the prompt row, so transcript text is not read as them.
QUEUED_ROW_WINDOW = 6
# Cursor's framed follow-ups box must start within this many rows above the prompt row and end above it.
FOLLOWUPS_WINDOW = 15
FOLLOWUPS_TOP = "┌─ follow-ups"
FOLLOWUPS_BOTTOM = "└"
FRAME_SIDE = "│"
# The hint Cursor shows once the selected follow-up is steering: another Enter would interrupt.
INTERRUPT_HINT = "enterinterruptandsend"
# Enough of the message body to tell its queued block apart, short enough to survive truncation.
QUEUED_KEY_CHARS = 24
STEERING_MARK = "·steering"
HEADER = re.compile(r"^\[agent [^\]]+, not operator(, reply wanted)?\] ")
WHITESPACE = re.compile(r"\s+")
# One leading glyph from a known set a TUI may draw before a queued row: a bullet, arrow, or dash.
QUEUED_GLYPH = re.compile(r"^[•·›>→*○-]\s*")
ALREADY_STEERING = "the message already shows as steering, so no Enter was pressed; another would interrupt the turn"


def steer_method(tui: str | None) -> str:
    """Return the steer method the named TUI profile declares; none_verified when there is no profile."""
    profile = load_profiles().get(tui or "")
    return profile.get("steer", "none_verified") if profile else "none_verified"


def message_key(text: str) -> tuple[str, bool]:
    """Return (key, exact): the squashed header plus the body's opening, and whether that is the whole body.

    The body part tells messages from one sender apart; a body shorter than QUEUED_KEY_CHARS must match whole.
    """
    header = HEADER.match(text)
    head = WHITESPACE.sub("", header.group(0)) if header else ""
    body = WHITESPACE.sub("", text[header.end():] if header else text)
    if len(body) < QUEUED_KEY_CHARS:
        return head + body, True
    return head + body[:QUEUED_KEY_CHARS], False


def queued_rows(lines: list[str], profile: dict[str, Any]) -> list[str]:
    """The rows just above the prompt row, each without one leading glyph and with all whitespace removed."""
    try:
        region = input_region(lines, profile)
    except SendError:
        return []
    prompt_row = len(lines) - len(region)
    box = followups_box(lines, prompt_row)
    if box is not None:
        return [_squash(row.strip().removeprefix(FRAME_SIDE).removesuffix(FRAME_SIDE)) for row in box]
    return [_squash(row) for row in lines[max(0, prompt_row - QUEUED_ROW_WINDOW):prompt_row]]


def _squash(row: str) -> str:
    """The row without one leading glyph and with all whitespace removed."""
    return WHITESPACE.sub("", QUEUED_GLYPH.sub("", row.strip()))


def followups_box(lines: list[str], prompt_row: int) -> list[str] | None:
    """The inner rows of Cursor's framed follow-ups box above the prompt row, or None when it is not there.

    The top border must sit within FOLLOWUPS_WINDOW rows above the prompt row, with its bottom border below it.
    """
    start = max(0, prompt_row - FOLLOWUPS_WINDOW)
    tops = [i for i in range(start, prompt_row) if lines[i].strip().startswith(FOLLOWUPS_TOP)]
    if not tops:
        return None
    top = tops[-1]
    for end in range(top + 1, prompt_row):
        if lines[end].strip().startswith(FOLLOWUPS_BOTTOM):
            return lines[top + 1:end]
    return None


def _starts_here(rows: list[str], start: int, key: str, exact: bool) -> bool:
    """True when a message block begins at the start of rows[start], continuing onto the rows below it."""
    if not rows[start]:
        return False
    if not exact:
        return "".join(rows[start:]).startswith(key)
    return any("".join(rows[start:end]).removesuffix(STEERING_MARK) == key for end in range(start + 1, len(rows) + 1))


def matching_rows(rows: list[str], key: str, exact: bool) -> list[int]:
    """The rows where the message's block begins; never a match in the middle of a row."""
    return [i for i in range(len(rows)) if _starts_here(rows, i, key, exact)]


def queued_row_state(lines: list[str], profile: dict[str, Any], text: str, before: list[str]) -> str:
    """Classify the message's queued block: queued, steering, absent, or ambiguous (never press on it).

    The block must begin at a row start exactly once now and not at all in the screen read before the send, and
    no steering mark may sit above it; a mark in or below it belongs to this message, the newest in the queue.
    """
    key, exact = message_key(text)
    rows = queued_rows(lines, profile)
    starts = matching_rows(rows, key, exact)
    if not key or matching_rows(queued_rows(before, profile), key, exact) or len(starts) > 1:
        return "ambiguous"
    if not starts:
        return "absent"
    if any(STEERING_MARK in row for row in rows[:starts[0]]):
        return "ambiguous"
    below = rows[starts[0]:]
    return "steering" if any(STEERING_MARK in row or INTERRUPT_HINT in row for row in below) else "queued"


class Steerer:
    """Run the steps after the text's own Enter for one claimed send."""

    def __init__(self, runner: HerdrRunner, pane_id: str, sleep: Callable[[float], None]):
        self.runner = runner
        self.pane_id = pane_id
        self.sleep = sleep

    def after_send(self, text: str, tui: str | None, agent_status: str | None,
                   before: list[str]) -> dict[str, Any]:
        """Return the report's steer block, pressing the second Enter only when it is confirmed safe."""
        method = steer_method(tui)
        block: dict[str, Any] = {"method": method}
        if method != "enter_then_enter":
            return {**block, "result": "agent_handles"}
        if agent_status != "working":
            return {**block, "result": "not_needed"}
        detail = self._second_enter(text, load_profiles()[tui or ""], before)
        if detail == ALREADY_STEERING:
            return {**block, "result": "steered", "detail": detail}
        if detail:
            return {**block, "result": "sent_not_steered", "detail": detail}
        return {**block, "result": "steered"}

    def _second_enter(self, text: str, profile: dict[str, Any], before: list[str]) -> str | None:
        """Press one Enter once the queued row is confirmed; return why not, or None when it was pressed."""
        reason = None
        for read in range(CONFIRM_READS):
            if read:
                self.sleep(CONFIRM_DELAY_S)
            reason, retry = self._unconfirmed(text, profile, before)
            if reason is None:
                return self._press_enter()
            if not retry:
                return reason
        return reason

    def _press_enter(self) -> str | None:
        """Send the one extra Enter; return why it failed, or None."""
        try:
            self.runner.send(["pane", "send-keys", self.pane_id, "enter"])
        except SendError as e:
            return f"second Enter failed: {e.message}"
        return None

    def _unconfirmed(self, text: str, profile: dict[str, Any], before: list[str]) -> tuple[str | None, bool]:
        """Read the screen once; return (why the second Enter is not safe yet, whether to read again)."""
        try:
            lines = read_visible_screen(self.runner, self.pane_id, profile)
            check_lines_empty(lines, profile)
            state = queued_row_state(lines, profile, text, before)
        except SendError as e:
            return f"screen check failed: {e.message}", True
        if state == "steering":
            return ALREADY_STEERING, False
        if state == "ambiguous":
            return ("the queued rows are ambiguous (the message matched more than once, was already on screen "
                    "before the send, or sits behind a steering row), so no Enter was pressed"), False
        if state == "absent":
            return "the queued message did not show above an empty input box", True
        return None, False
