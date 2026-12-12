"""Wake files in a lead's inbox: the multi-line wake body behind the one-line WAKE ping (R-FLEET-005)."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .yamlio import atomic_write

# The glob *-wake.md also matches the old -leader-wake-wake.md names, so tidy_inbox still sweeps them.
SUFFIX = "-wake.md"


@dataclass
class WakeBody:
    """What one wake file says; evidence and board reasons live only here, never in the typed line."""

    reasons: list[str]
    evidence: list[str] = field(default_factory=list)
    board_blocked: list[str] = field(default_factory=list)
    duties: bool = False
    running_review: bool = False
    warnings: list[str] = field(default_factory=list)
    alarm: str = ""


# The fixed instructions live in the lead's AGENTS.md; a wake file names only what varies per wake.
POINTER = 'see AGENTS.md "Handling a WAKE".'


def _section(title: str, override: str, items: list[str]) -> list[str]:
    """Return one wake file section: a pointer line, or the policy's override text when one is set."""
    text = override.rstrip()
    if not text:
        return ["", f"{title}: {POINTER}", *items]
    return ["", f"{title}:", *items, text]


def render(body: WakeBody, prompt: dict) -> str:
    """Return the wake file text; each prompt template is an optional override and empty means no text."""
    reasons = ", ".join(body.reasons)
    header = prompt.get("header", "").replace("{reasons}", reasons).rstrip()
    parts = [*([header] if header else []), f"WAKE: {reasons}"]
    parts += _section("Verify before acting", prompt.get("verify_line", ""), [])[1:]
    if body.alarm:
        parts += ["", f"ALARM: {body.alarm}"]
    if body.evidence:
        parts += ["", "Evidence:", *body.evidence]
    if body.board_blocked:
        parts += _section("Board blocked", prompt.get("board_blocked", ""), body.board_blocked)
    if body.running_review:
        parts += _section("Running review", prompt.get("running_review", ""), [])
    if body.duties:
        parts += _section("Hourly duties", prompt.get("hourly_duties", ""), [])
    if body.warnings:
        parts += ["", "Warnings:", *body.warnings]
    return "\n".join(parts) + "\n"


def stamp(now: float) -> str:
    """Return a sortable UTC file-name timestamp."""
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def write_wake(inbox: Path, now: float, text: str) -> Path:
    """Write the wake file into the inbox and return its absolute path."""
    path = (inbox / f"{stamp(now)}{SUFFIX}").resolve()
    atomic_write(path, text)
    return path


def tidy_inbox(inbox: Path, now: float, ttl_seconds: int, retention_days: int, superseded: bool) -> None:
    """Move unread wake files that expired (or all of them, when a new wake supersedes them) to read/,
    and delete read wake files older than the retention."""
    read = inbox / "read"
    for path in sorted(inbox.glob(f"*{SUFFIX}")):
        with contextlib.suppress(FileNotFoundError):  # the lead moved or removed it meanwhile
            if superseded or now - path.stat().st_mtime > ttl_seconds:
                read.mkdir(parents=True, exist_ok=True)
                path.replace(read / path.name)
    if read.is_dir():
        for path in read.glob(f"*{SUFFIX}"):
            with contextlib.suppress(FileNotFoundError):
                if now - path.stat().st_mtime > retention_days * 86400:
                    path.unlink()


def utc_iso(now: float) -> str:
    """Return an ISO 8601 UTC timestamp for log entries."""
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
