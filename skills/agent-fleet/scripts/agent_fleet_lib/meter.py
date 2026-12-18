"""The meter reader's logic: run a pool's meter, check its output, and keep METER lines (spec: Meter Reader)."""

from __future__ import annotations

import math
import os
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone

from . import cli_tolerance, yaml_lite

MAX_OUTPUT_BYTES = 65536
KEYS = ("used_percent", "window_start", "resets_at")
STAMP = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True)
class Reading:
    """One meter reading; error is set, and the values are unset, when the reading is unreadable."""

    read_at: datetime
    used: float = 0.0
    start: datetime | None = None
    resets: datetime | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        """Return whether the reading holds values."""
        return not self.error


class Unreadable(cli_tolerance.ToolError):
    """The fault that makes a reading unreadable; the message is our own text, never meter output."""


def fmt(moment: datetime) -> str:
    """Return a UTC timestamp to the second."""
    return moment.astimezone(timezone.utc).strftime(STAMP)


def number(value: float) -> str:
    """Return a percentage with no trailing .0."""
    return f"{value:g}"


def _timestamp(key: str, value: object) -> datetime:
    """Return value as a UTC datetime; raise Unreadable when it is not an ISO timestamp with a time zone."""
    if not isinstance(value, str):
        raise Unreadable(f"{key} is not a timestamp")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as error:
        raise Unreadable(f"{key} is not a timestamp") from error
    if moment.tzinfo is None:
        raise Unreadable(f"{key} has no time zone")
    return moment.astimezone(timezone.utc)


def parse_output(text: str, read_at: datetime) -> Reading:
    """Check untrusted meter output and return the reading it reports; raise Unreadable on any fault."""
    try:
        data = yaml_lite.loads(text)
    except yaml_lite.YamlLiteError as error:
        raise Unreadable("output is not valid YAML") from error
    if not isinstance(data, dict):
        raise Unreadable("output is not a YAML mapping")
    missing = [key for key in KEYS if key not in data]
    if missing:
        raise Unreadable(f"output omits {', '.join(missing)}")
    used = data["used_percent"]
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used) or not 0 <= used <= 100:
        raise Unreadable("used_percent is not a number from 0 to 100")
    start, resets = _timestamp("window_start", data["window_start"]), _timestamp("resets_at", data["resets_at"])
    if resets <= start:
        raise Unreadable("resets_at is not later than window_start")
    if resets <= read_at:
        raise Unreadable("resets_at is not in the future")
    return Reading(read_at=read_at, used=float(used), start=start, resets=resets)


def _kill_group(process: subprocess.Popen) -> None:
    """Kill the command's process group; a group already gone is fine."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _wait(process: subprocess.Popen, timeout: float) -> int:
    """Wait for the command, then kill its whole group, so nothing it started outlives the read."""
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise Unreadable(f"command timed out after {number(timeout)}s") from error
    finally:
        _kill_group(process)


def run_command(argv: list[str], timeout: float) -> str:
    """Run argv with no shell in its own process group, bounded by timeout; return its stdout."""
    with tempfile.TemporaryFile() as output:
        try:
            with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                                  start_new_session=True) as process:
                code = _wait(process, timeout)
        except OSError as error:
            raise Unreadable(f"command could not start: {error.strerror or 'error'}") from error
        if code:
            raise Unreadable(f"command exited {code}")
        output.seek(0)
        raw = output.read(MAX_OUTPUT_BYTES + 1)
    if len(raw) > MAX_OUTPUT_BYTES:
        raise Unreadable(f"output is over {MAX_OUTPUT_BYTES} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Unreadable("output is not UTF-8") from error


def read(argv: list[str], timeout: float, read_at: datetime) -> Reading:
    """Run the meter and return its reading, or an unreadable reading naming why."""
    try:
        return parse_output(run_command(argv, timeout), read_at)
    except Unreadable as error:
        return Reading(read_at=read_at, error=str(error))


def meter_text(pool: str, reading: Reading) -> str:
    """Return the event text of a METER line for this reading."""
    head = f"METER {pool} {fmt(reading.read_at)}"
    if not reading.ok:
        return f"{head} unreadable: {reading.error}"
    return f"{head} ok used={number(reading.used)} start={fmt(reading.start)} resets={fmt(reading.resets)}"


def _body(text: str) -> str:
    """Return a METER event text without its read_at, for comparing readings."""
    words = text.split(" ", 3)
    return " ".join(words[:2] + words[3:])


def event_text(entry: str) -> str:
    """Return an event-log line without the writer's leading stamp."""
    return entry.split(" ", 1)[1] if " " in entry else ""


def meter_lines(entries: list[str], pool: str) -> list[str]:
    """Return the event texts of the pool's METER lines, oldest first."""
    prefix = f"METER {pool} "
    return [text for text in map(event_text, entries) if text.startswith(prefix)]


def should_record(entries: list[str], pool: str, reading: Reading, decided: bool) -> bool:
    """A METER line is written when the gate decides for the pool or the reading differs from the last line."""
    if decided:
        return True
    last = meter_lines(entries, pool)
    return not last or _body(last[-1]) != _body(meter_text(pool, reading))


def parse_stamp(text: str) -> datetime:
    """Parse a UTC timestamp to the second; raise ValueError when it is not one."""
    return datetime.strptime(text, STAMP).replace(tzinfo=timezone.utc)


def parse_meter_text(text: str) -> Reading | None:
    """Parse a METER event text back to a reading; return None when it is not a well-formed line."""
    words = text.split(" ")
    try:
        read_at = parse_stamp(words[2])
        if words[3] == "unreadable:":
            return Reading(read_at=read_at, error=text.split(" unreadable: ", 1)[1])
        if words[3] != "ok" or len(words) != 7:
            return None
        fields = dict(word.split("=", 1) for word in words[4:])
        return Reading(read_at=read_at, used=float(fields["used"]), start=parse_stamp(fields["start"]),
                       resets=parse_stamp(fields["resets"]))
    except (IndexError, KeyError, ValueError):
        return None


def recorded(entries: list[str], pool: str, now: datetime, max_age: int) -> Reading:
    """Return the pool's last recorded reading; none (as after a rotation), malformed, or stale is unreadable."""
    lines = meter_lines(entries, pool)
    reading = parse_meter_text(lines[-1]) if lines else None
    if reading is None:
        return Reading(read_at=now, error="malformed METER line" if lines else "no METER line")
    if (now - reading.read_at).total_seconds() > max_age:
        return Reading(read_at=now, error="stale METER line")
    return reading


def mark(now: datetime, start: datetime, resets: datetime) -> float:
    """Return the straight-line mark from window_start to resets_at, limited to 0 through 100; the one shared copy."""
    share = 100 * (now - start).total_seconds() / (resets - start).total_seconds()
    return min(100.0, max(0.0, share))
