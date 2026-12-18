"""Inbox message files: write, list, find, and move them (spec: docs/specs/agent-mail.md).

The paths come from the shared fleet configuration reader; this module has no path rules of its own.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from fleet_config import unique_named

from . import cli_tolerance, fleet_config, yaml_lite
from .errors import FleetError

READ = "read"
WAKE_SUFFIX = "-wake.md"
DAEMON = "fleet-monitor"
# A sender's name as it appears in a file name.
SENDER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
# The date at the start of a file name: the current stamp, a wake stamp, or an old <date>-<sender>-<topic> date.
NAME_DATE = re.compile(r"(?P<date>\d{8}T\d{6,12}Z|\d{4}-\d{2}-\d{2}(?:T\d{2}:?\d{2}(?::?\d{2})?Z?)?)-(?P<rest>.+)")


class MailError(FleetError):
    """A refused name, a missing id, or a file the tool cannot write; exit 1."""


@dataclass(frozen=True)
class Message:
    """What a message file records."""

    sender: str
    recipient: str
    sent: str
    subject: str | None
    text: str


@dataclass(frozen=True)
class Item:
    """One file in an inbox or its read/ folder, as list, read, and delete see it."""

    id: str
    kind: str
    sender: str
    sent: str
    subject: str | None
    state: str
    path: Path

    def listing(self) -> dict:
        """Return the mapping list prints for this item."""
        shown: dict = {"id": self.id, "kind": self.kind, "from": self.sender, "sent": self.sent}
        if self.subject:
            shown["subject"] = self.subject
        shown.update(state=self.state, path=str(self.path))
        return shown


def stamp(now: float) -> str:
    """Return the send time as the file name's YYYYMMDDTHHMMSSZ."""
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def iso(now: float) -> str:
    """Return the send time as the front matter's ISO 8601 UTC value."""
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def render(message: Message) -> str:
    """Return the file text: front matter with quoted values, then the message text."""
    fields = {"from": message.sender, "to": message.recipient, "sent": message.sent, "subject": message.subject}
    lines = [f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items() if value]
    return "---\n" + "\n".join(lines) + "\n---\n" + message.text.rstrip("\n") + "\n"


def front_matter(text: str) -> tuple[dict | None, str]:
    """Return the front matter mapping, or None when there is none, and the text after it."""
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 3)
    if end < 0:
        return None, text
    try:
        data = yaml_lite.loads(text[4:end + 1])
    except yaml_lite.YamlLiteError:
        return None, text
    return (data, text[end + 5:]) if isinstance(data, dict) else (None, text)


def sender_part(sender: str) -> str:
    """Return the name part of name@fleet, refusing one that cannot be part of a file name."""
    name = sender.partition("@")[0]
    if not SENDER_NAME.fullmatch(name):
        raise MailError(f"sender {name!r} must be letters, digits, '.', '_', or '-'")
    return name


def write_message(inbox: Path, message: Message, now: float, dry_run: bool = False) -> Path:
    """Write message as a new file in inbox and return its path; a clash adds a numeric suffix, never overwriting."""
    base = f"{stamp(now)}-{sender_part(message.sender)}"
    if dry_run:
        return _free_name(inbox, base)
    try:
        descriptor, temporary = tempfile.mkstemp(dir=inbox, prefix=".mail-", suffix=".tmp")
    except OSError as error:
        raise MailError(f"cannot write a message in {inbox}: {error.strerror or error}") from error
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(render(message))
            handle.flush()
            os.fsync(handle.fileno())
        return _link_new(Path(temporary), inbox, base)
    except OSError as error:
        raise MailError(f"cannot write a message in {inbox}: {error.strerror or error}") from error
    finally:
        Path(temporary).unlink(missing_ok=True)


def _free_name(directory: Path, base: str, suffix: str = ".md") -> Path:
    """Return the first of base, base-2, base-3, ... that names no file in directory."""
    number = 1
    while True:
        path = directory / f"{base}{f'-{number}' if number > 1 else ''}{suffix}"
        if not path.exists() and not path.is_symlink():
            return path
        number += 1


def _link_new(temporary: Path, directory: Path, base: str) -> Path:
    """Give the written file its final name with a hard link, which fails rather than replace a file."""
    while True:
        path = _free_name(directory, base)
        try:
            os.link(temporary, path)
        except FileExistsError:
            continue
        return path


def deliver(config: fleet_config.FleetConfig, recipient: str, sender: str, text: str, *, subject: str | None,
            now: float, notes: TextIO, dry_run: bool = False) -> Path:
    """The send path: write text from sender to recipient's inbox, creating missing paths; return the file path.

    herdr_send.py calls this for content over the channel limit, with the sender it already resolved.
    """
    key = config.message_agent(recipient)
    name, at, fleet = sender.partition("@")
    sender = match_key(config, name) + at + fleet
    inbox = config.ensure_inbox(key, notes, dry_run)
    return write_message(inbox, Message(sender, key, iso(now), subject, text), now, dry_run)


def match_key(config: fleet_config.FleetConfig, name: str) -> str:
    """Return the agents map key equal to name without regard to case, or name itself when none is."""
    return unique_named(config.entries, name, error=FleetError) or name


def read_item(path: Path, state: str, senders: list[str]) -> Item:
    """Return the item a file holds; a file without front matter is a wake file or an old-style message."""
    data, _ = front_matter(_read(path))
    modified = iso(path.stat().st_mtime)
    if data is not None:
        return Item(path.name.removesuffix(".md"), "message", str(data.get("from", "")),
                    str(data.get("sent") or modified), _subject(data.get("subject")), state, path)
    if path.name.endswith(WAKE_SUFFIX):
        return Item(path.name.removesuffix(WAKE_SUFFIX), "wake", DAEMON, modified, None, state, path)
    sender, sent, topic = _old_name(path.name.removesuffix(".md"), senders)
    return Item(path.name.removesuffix(".md"), "message", sender, sent or modified, topic, state, path)


def _subject(value: object) -> str | None:
    return str(value) if value not in (None, "") else None


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise MailError(f"cannot read {path}: {error.strerror or error}") from error


def _old_name(stem: str, senders: list[str]) -> tuple[str, str | None, str | None]:
    """Read sender, send time, and topic from <date>-<sender>-<topic>; the longest known sender wins."""
    match = NAME_DATE.fullmatch(stem)
    if match is None:
        return "", None, None
    rest = match["rest"]
    known = [name for name in senders if rest.casefold() == name.casefold()
             or rest.casefold().startswith(name.casefold() + "-")]
    sender = max(known, key=len) if known else rest.split("-", 1)[0]
    topic = rest[len(sender) + 1:] or None
    moment = cli_tolerance.parse_timestamp(_spaced(match["date"]))
    return sender, iso(moment.timestamp()) if moment else None, topic


def _spaced(date: str) -> str:
    """Return a file-name date in a form parse_timestamp reads; a bare date is read as midnight UTC."""
    compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})\d*Z", date)
    if compact:
        year, month, day, hour, minute, second = compact.groups()
        return f"{year}-{month}-{day}T{hour}:{minute}:{second}Z"
    if "T" not in date:
        return f"{date}T00:00Z"
    day, _, time_part = date.partition("T")
    digits = time_part.rstrip("Z").replace(":", "")
    return f"{day}T{digits[:2]}:{digits[2:4]}:{digits[4:6] or '00'}Z"


def items(inbox: Path, include_read: bool, senders: list[str]) -> list[Item]:
    """Return the inbox's unread items, and with include_read those in read/ too, oldest first."""
    found = [read_item(path, "unread", senders) for path in _files(inbox)]
    if include_read:
        found += [read_item(path, "read", senders) for path in _files(inbox / READ)]
    return sorted(found, key=lambda item: (item.sent, item.id))


def _files(directory: Path) -> list[Path]:
    """Return the regular, not hidden files of directory."""
    try:
        return [path for path in directory.iterdir() if path.is_file() and not path.name.startswith(".")]
    except FileNotFoundError:
        return []
    except OSError as error:
        raise MailError(f"cannot read {directory}: {error.strerror or error}") from error


def find(inbox: Path, given: str, senders: list[str]) -> Item:
    """Return the one item whose id equals given, or starts with it, without regard to case; unread wins a tie."""
    wanted = given.casefold()
    every = items(inbox, True, senders)
    exact = [item for item in every if item.id.casefold() == wanted]
    if exact:
        return min(exact, key=lambda item: item.state != "unread")
    matches = [item for item in every if item.id.casefold().startswith(wanted)]
    if not matches:
        raise MailError(f"no message {given!r} in {inbox} or its {READ}/")
    if len(matches) > 1:
        raise MailError(f"{given!r} matches {len(matches)} items: {', '.join(item.id for item in matches)}")
    return matches[0]


def read_target(inbox: Path, item: Item) -> Path:
    """Return where move_to_read would put item: its name in read/, with a numeric suffix on a clash."""
    return _free_name(inbox / READ, item.path.stem, item.path.suffix)


def move_to_read(inbox: Path, item: Item, dry_run: bool, target: Path | None = None) -> Path:
    """Rename an unread item into read/, at target or its read_target; return its new path."""
    target = target or read_target(inbox, item)
    if dry_run:
        return target
    try:
        item.path.rename(target)
    except OSError as error:
        raise MailError(f"cannot move {item.path} to {target}: {error.strerror or error}") from error
    return target


def remove(item: Item, dry_run: bool) -> None:
    """Remove an item's file; delete --force only."""
    if dry_run:
        return
    try:
        item.path.unlink()
    except OSError as error:
        raise MailError(f"cannot remove {item.path}: {error.strerror or error}") from error


def body(item: Item) -> str:
    """Return the item's text: a message without its front matter, a wake file whole."""
    return front_matter(_read(item.path))[1].lstrip("\n")
