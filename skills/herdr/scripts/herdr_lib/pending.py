"""Saved herdr_send messages: one file per message, delivered oldest first.

Layout under the state root (HERDR_SEND_STATE_DIR, else $XDG_STATE_HOME/herdr-send, else
~/.local/state/herdr-send):

    <server>/<pane>/<id>.json        waiting for delivery
    <server>/<pane>/<id>.sending     claimed by one sender (atomic rename) while it sends
    <server>/<pane>/sent/<id>.json   delivered; kept for SENT_KEEP so a repeated prompt can find it
    <server>/<pane>/dead/<id>.json   never sent (expired, pane gone, interrupted, failed, or dropped)

Files are JSON because the scripts are stdlib-only; `pending list --yaml` shows them as YAML.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from . import config_paths, locked_file

MIN_TTL = 1800.0
SENDING_STALE = 60.0
SENT_KEEP = 3600.0
DEAD_KEEP = 7 * 86400.0
# A repeated identical prompt within this many seconds is not saved again (spec: cli-tolerance.md, Retried Commands).
REPEAT_WINDOW = 60.0
# A message shorter than this, after the header, is never treated as a repeat, so a second "OK" is sent.
MIN_REPEAT_LENGTH = 20
# Left under the state root once the sender-name cutover has swept every store (spec: fleet-roles.md, Decisions).
CUTOVER_MARKER = ".sender-name-cutover-done"


def sender_matches(saved: str | None, wanted: str | None) -> bool:
    """Compare sender identities without treating an absent sender as an empty name."""
    if saved is None or wanted is None:
        return saved is wanted
    if "@" not in wanted:
        return saved.split("@", 1)[0].casefold() == wanted.casefold()
    return saved.casefold() == wanted.casefold()


def _same_request(record: dict[str, Any], text: str, sender: str | None) -> bool:
    """Compare request text, ignoring sender spelling only within its generated header."""
    saved_sender = record.get("from_name")
    if not sender_matches(saved_sender, sender):
        return False
    saved_text = record.get("text")
    prefix = f"[agent {saved_sender}@"
    if sender is not None and isinstance(saved_text, str) and saved_text.startswith(prefix):
        saved_text = f"[agent {sender}@" + saved_text[len(prefix):]
    return saved_text == text


def state_root() -> Path:
    """Return the state root directory."""
    override = os.environ.get("HERDR_SEND_STATE_DIR")
    if override:
        return Path(override)
    return config_paths.xdg_home(os.environ, "STATE") / "herdr-send"


def server_key() -> str:
    """Name the herdr server by a short hash of its socket path, since pane IDs are per server."""
    socket = os.environ.get("HERDR_SOCKET_PATH", "")
    return hashlib.sha256(socket.encode()).hexdigest()[:12] if socket else "default"


def iso(ts: float) -> str:
    """Format a timestamp as UTC ISO 8601."""
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def new_message_id(now: float) -> str:
    """Return a message ID that sorts by creation time."""
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{stamp}-{secrets.token_hex(3)}"


def _private_dir(path: Path) -> Path:
    """Create path (and parents) as a user-only directory."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def _write(path: Path, data: dict[str, Any]) -> None:
    """Write JSON atomically, synced to disk, with user-only permissions."""
    locked_file.write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", mode=0o600)


def _read(path: Path) -> dict[str, Any] | None:
    """Read one record, or None when it is gone or unreadable."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _age(path: Path, now: float) -> float:
    """Seconds since path changed; 0 when another sender already removed it."""
    try:
        return now - path.stat().st_mtime
    except FileNotFoundError:
        return 0.0


_DIR_NAME = re.compile(r"^(w[0-9A-Za-z]+)-(p[0-9A-Za-z]+)$")


def dir_name(pane_id: str) -> str:
    """Return the directory name for a pane ID: w1:p2 is stored as w1-p2."""
    return pane_id.replace(":", "-").replace("/", "-")


def pane_id_from_dir(name: str) -> str:
    """Return the herdr pane ID a store directory holds, so reports always show the w1:p2 form."""
    match = _DIR_NAME.match(name)
    return f"{match.group(1)}:{match.group(2)}" if match else name


class PaneStore:
    """Saved messages for one target pane on one herdr server."""

    def __init__(self, pane_id: str, root: Path | None = None):
        """Open the store of pane_id, given as a herdr pane ID (w1:p2) or as its directory name (w1-p2)."""
        self.pane_id = pane_id_from_dir(pane_id)
        self.dir = (root or state_root()) / server_key() / dir_name(self.pane_id)

    def _path(self, message_id: str, suffix: str = ".json", sub: str | None = None) -> Path:
        return (self.dir / sub if sub else self.dir) / f"{message_id}{suffix}"

    def save(self, record: dict[str, Any]) -> None:
        """Save a new waiting message."""
        _private_dir(self.dir)
        _write(self._path(record["message_id"]), record)

    def update(self, message_id: str, **fields: Any) -> bool:
        """Merge fields into a waiting message; False when it is no longer waiting."""
        path = self._path(message_id)
        record = _read(path)
        if record is None:
            return False
        record.update(fields)
        _write(path, record)
        return True

    def waiting(self) -> list[dict[str, Any]]:
        """Return waiting messages, oldest first."""
        if not self.dir.is_dir():
            return []
        records = (_read(p) for p in sorted(self.dir.glob("*.json")))
        return [r for r in records if r is not None]

    def claim(self, message_id: str, claimed_by: str | None) -> dict[str, Any] | None:
        """Claim a waiting message by atomic rename; None when another sender got it first."""
        src, dst = self._path(message_id), self._path(message_id, ".sending")
        try:
            # Touch before the rename, which keeps the mtime, so a sweep never reads a fresh claim as stale.
            os.utime(src)
            os.rename(src, dst)
        except FileNotFoundError:
            return None
        record = _read(dst)
        if record is None or "text" not in record:
            # Killed or unreadable under us: never send a record without its text.
            return None
        record.update(claimed_by=claimed_by, claimed_at=iso(time.time()))
        _write(dst, record)
        return record

    def mark_sent(self, message_id: str, delivered_by: str | None) -> None:
        """Record a claimed message as delivered."""
        src = self._path(message_id, ".sending")
        record = _read(src) or {"message_id": message_id}
        record.update(delivered_by=delivered_by, delivered_at=iso(time.time()))
        _private_dir(self.dir / "sent")
        _write(self._path(message_id, sub="sent"), record)
        src.unlink(missing_ok=True)

    def sent(self, message_id: str) -> dict[str, Any] | None:
        """Return the delivery record of a message; it stays until the sweep of delivered records."""
        return _read(self._path(message_id, sub="sent"))

    def recent(self, text: str, from_name: str | None, now: float, field: str = "text") -> dict[str, Any] | None:
        """Return a waiting record created, or a delivered record delivered, within REPEAT_WINDOW with the same
        field value and from_name; a delivered one has delivered_at set."""
        sent_dir = self.dir / "sent"
        delivered = [r for r in (_read(p) for p in sorted(sent_dir.glob("*.json"))) if r] if sent_dir.is_dir() else []
        candidates = [(r, "created") for r in self.waiting()] + [(r, "delivered_at") for r in delivered]
        for record, stamp in candidates:
            when = record.get(stamp)
            if ((_same_request(record, text, from_name) if field == "text" else
                 record.get(field) == text and sender_matches(record.get("from_name"), from_name)) and when
                    and now - datetime.fromisoformat(when).timestamp() <= REPEAT_WINDOW):
                return record
        return None

    def kill(self, message_id: str, reason: str, suffix: str = ".json") -> dict[str, Any] | None:
        """Move a message to dead/ with a reason; it is never sent."""
        # Rename first, as claim does, so a message is either killed or sent, never both.
        dst = self._path(message_id, sub="dead")
        _private_dir(self.dir / "dead")
        try:
            os.rename(self._path(message_id, suffix), dst)
        except FileNotFoundError:
            return None
        record = _read(dst) or {"message_id": message_id}
        record.update(dead_reason=reason, dead_at=iso(time.time()), reported=False)
        _write(dst, record)
        return record

    def dead(self, message_id: str) -> dict[str, Any] | None:
        """Return a dead record, if any."""
        return _read(self._path(message_id, sub="dead"))

    def sweep(self, now: float) -> None:
        """Expire old waiting messages, retire stuck claims, and prune old records."""
        if not self.dir.is_dir():
            return
        for record in self.waiting():
            if record.get("expires_ts", now + 1) <= now:
                self.kill(record["message_id"], "expired")
        for path in self.dir.glob("*.sending"):
            if _age(path, now) > SENDING_STALE:
                # The sender died mid-send; it may have been delivered, so never resend it.
                self.kill(path.stem, "interrupted_during_send", ".sending")
        for sub, keep in (("sent", SENT_KEEP), ("dead", DEAD_KEEP)):
            for path in (self.dir / sub).glob("*.json") if (self.dir / sub).is_dir() else ():
                if _age(path, now) > keep:
                    path.unlink(missing_ok=True)

    def unreported_dead(self) -> list[dict[str, Any]]:
        """Return dead records not yet reported, marking them reported."""
        out = []
        dead_dir = self.dir / "dead"
        for path in sorted(dead_dir.glob("*.json")) if dead_dir.is_dir() else ():
            record = _read(path)
            if record and not record.get("reported"):
                record["reported"] = True
                _write(path, record)
                out.append(summarize(record))
        return out

    def all_sent(self) -> list[dict[str, Any]]:
        """Return the sent records still kept for SENT_KEEP."""
        return _summaries(self.dir / "sent")

    def all_dead(self) -> list[dict[str, Any]]:
        """Return every dead record."""
        return _summaries(self.dir / "dead")


def _summaries(directory: Path) -> list[dict[str, Any]]:
    records = (_read(p) for p in sorted(directory.glob("*.json"))) if directory.is_dir() else ()
    return [summarize(r) for r in records if r]


def summarize(record: dict[str, Any]) -> dict[str, Any]:
    """Return the report view of a record, without the full message text."""
    keys = ("message_id", "created", "expires", "attempts", "last_refusal", "dead_reason", "sender_pane",
            "from_name", "delivered_by", "delivered_at")
    view = {k: record[k] for k in keys if k in record}
    text = record.get("text", "")
    view["text_preview"] = text[:80] + ("..." if len(text) > 80 else "")
    return view


def all_pane_stores(root: Path | None = None) -> list[PaneStore]:
    """Return a store for every pane with saved state on this server."""
    base = (root or state_root()) / server_key()
    if not base.is_dir():
        return []
    return [PaneStore(p.name, root) for p in sorted(p for p in base.iterdir() if p.is_dir())]


def drop_role_records(root: Path, notes: TextIO) -> int:
    """Archive old queued messages in recognized pane stores without deleting their contents, once per state root.

    The sweep leaves CUTOVER_MARKER under root, and a later command that finds it reads no store.
    """
    marker = root / CUTOVER_MARKER
    if marker.exists():
        return 0
    count = 0
    for store in all_pane_stores(root):
        if not _DIR_NAME.fullmatch(store.dir.name):
            continue
        for record in store.waiting():
            if "from_name" in record or "from_role" not in record:
                continue
            message_id = record.get("message_id")
            if not isinstance(message_id, str) or Path(message_id).name != message_id:
                continue
            if store.kill(message_id, "sender_name_cutover") is not None:
                count += 1
    if count:
        print(f"Note: dropped {count} saved role-addressed messages after the --from cutover", file=notes)
    _private_dir(root)
    marker.touch()
    return count
