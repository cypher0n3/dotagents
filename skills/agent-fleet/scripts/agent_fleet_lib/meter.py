"""Read meters and keep METER lines (spec: Fleet Budget, Windows and Readings; Agent Fleet, Meter Reader)."""

from __future__ import annotations

import math
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo

from . import cli_tolerance, yaml_lite
from .bounded import run_bounded

MAX_OUTPUT_BYTES = 65536
KEYS = ("window_start", "resets_at")
VALUE_KEYS = ("used_percent", "used_amount", "balance_amount")
STAMP = "%Y-%m-%dT%H:%M:%SZ"
LINE_KEYS = frozenset(("used", "start", "resets", "free_resets", "applicable", "free_expires", "kind"))


@dataclass(frozen=True)
class Reading:
    """One meter reading; error is set, and the values are unset, when the reading is unreadable."""

    read_at: datetime
    used: float = 0.0
    start: datetime | None = None
    resets: datetime | None = None
    error: str = ""
    value_kind: str = "used_percent"
    dry_run: bool = False
    resets_available: int | None = None
    resets_applicable: bool | None = None
    resets_expire_at: datetime | None = None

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
    values = [key for key in VALUE_KEYS if key in data]
    if len(values) != 1:
        raise Unreadable("output must name exactly one of used_percent, used_amount, balance_amount")
    key = values[0]
    used = data[key]
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used) or used < 0:
        raise Unreadable(f"{key} is not a finite nonnegative number")
    if key == "used_percent" and used > 1000:
        raise Unreadable("used_percent is not a number from 0 to 1000")
    start, resets = _timestamp("window_start", data["window_start"]), _timestamp("resets_at", data["resets_at"])
    if resets <= start:
        raise Unreadable("resets_at is not later than window_start")
    if resets <= read_at:
        raise Unreadable("resets_at is not in the future")
    return Reading(read_at=read_at, used=float(used), start=start, resets=resets, value_kind=key, **_free(data))


def _free(data: dict) -> dict:
    """Check the optional free reset values (Fleet Budget, Windows and Readings)."""
    result = {}
    if "resets_available" in data:
        count = data["resets_available"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise Unreadable("resets_available is not a whole number of at least 0")
        result["resets_available"] = count
    if "resets_applicable" in data:
        flag = data["resets_applicable"]
        if not isinstance(flag, bool) and (not isinstance(flag, int) or flag < 0):
            raise Unreadable("resets_applicable is not true, false, or a whole number of at least 0")
        result["resets_applicable"] = flag if isinstance(flag, bool) else flag > 0
    if "resets_expire_at" in data:
        result["resets_expire_at"] = _timestamp("resets_expire_at", data["resets_expire_at"])
    return result


def _free_fields(reading: Reading) -> str:
    fields = []
    if reading.resets_available is not None:
        fields.append(f" free_resets={reading.resets_available}")
    if reading.resets_applicable is not None:
        fields.append(f" applicable={str(reading.resets_applicable).lower()}")
    if reading.resets_expire_at is not None:
        fields.append(f" free_expires={fmt(reading.resets_expire_at)}")
    return "".join(fields)


def run_command(argv: list[str], timeout: float) -> str:
    """Run argv with no shell in its own process group, bounded by timeout; return its stdout."""
    with tempfile.TemporaryFile() as output:
        try:
            code, _, _ = run_bounded(argv, None, timeout, output=output)
        except subprocess.TimeoutExpired as error:
            raise Unreadable(f"command timed out after {number(timeout)}s") from error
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


def meter_text(pool: str, reading: Reading, *, dry_run: bool = False) -> str:
    """Return the event text of a METER line for this reading."""
    head = f"METER {pool} {fmt(reading.read_at)}"
    suffix = " dry-run" if dry_run or reading.dry_run else ""
    if not reading.ok:
        return f"{head} unreadable: {reading.error}{suffix}"
    kind = f" kind={reading.value_kind}" if reading.value_kind != "used_percent" else ""
    return (f"{head} ok used={number(reading.used)} start={fmt(reading.start)} "
            f"resets={fmt(reading.resets)}{_free_fields(reading)}{kind}{suffix}")


def event_text(entry: str) -> str:
    """Return an event-log line without the writer's leading stamp."""
    return entry.split(" ", 1)[1] if " " in entry else ""


def meter_lines(entries: list[str], pool: str) -> list[str]:
    """Return the event texts of the pool's METER lines, oldest first."""
    prefix = f"METER {pool} "
    return [text for text in map(event_text, entries) if text.startswith(prefix)]


def pending(reading: Reading) -> bool:
    """Return whether a readable window is waiting for its first use (Fleet Budget, Window Objects)."""
    return (reading.ok and not reading.used and reading.start is not None
            and timedelta(0) <= reading.read_at - reading.start <= timedelta(minutes=15))


def tolerance(reading: Reading, expected_hours: float | None = None) -> timedelta:
    """Return the shared window-time tolerance (Fleet Budget, Window Objects)."""
    length = timedelta(hours=expected_hours) if expected_hours is not None else reading.resets - reading.start
    return min(timedelta(hours=1), length / 10)


def spent(readings: list[Reading], current: Reading) -> float:
    """Return usage, or first balance minus current balance (Fleet Budget, Windows and Readings)."""
    if current.value_kind != "balance_amount":
        return current.used
    delta = tolerance(current)
    balances = [item for item in readings if item.ok and item.value_kind == "balance_amount"
                and item.start is not None and item.resets is not None and item.read_at <= current.read_at
                and abs(item.start - current.start) <= delta and abs(item.resets - current.resets) <= delta]
    first = min(balances, key=lambda item: item.read_at) if balances else current
    return first.used - current.used


def should_record(entries: list[str], pool: str, reading: Reading, decided: bool,
                  zone: tzinfo | None = None, *, expected_hours: float | None = None) -> bool:
    """Record decisions, changes beyond tolerance, and the first reading of each supplied local day."""
    lines = meter_lines(entries, pool)
    last = parse_meter_text(lines[-1]) if lines else None
    if decided or last is None:
        return True
    if zone is not None and last.read_at.astimezone(zone).date() != reading.read_at.astimezone(zone).date():
        return True
    if not reading.ok or not last.ok:
        return last.error != reading.error
    if _values(last) != _values(reading):
        return True
    if pending(last) and pending(reading):
        return False
    delta = tolerance(reading, expected_hours)
    return abs(last.start - reading.start) > delta or abs(last.resets - reading.resets) > delta


def _values(reading: Reading) -> tuple:
    return (reading.used, reading.value_kind, reading.resets_available, reading.resets_applicable,
            reading.resets_expire_at)


def parse_stamp(text: str) -> datetime:
    """Parse a UTC timestamp to the second; raise ValueError when it is not one."""
    return datetime.strptime(text, STAMP).replace(tzinfo=timezone.utc)


def parse_meter_text(text: str) -> Reading | None:
    """Parse a METER event text back to a reading; return None when it is not a well-formed line."""
    text = text.split(" carried-from ", 1)[0]
    dry_run = text.endswith(" dry-run")
    text = text.removesuffix(" dry-run")
    words = text.split(" ")
    try:
        read_at = parse_stamp(words[2])
        if words[3] == "unreadable:":
            return Reading(read_at=read_at, error=text.split(" unreadable: ", 1)[1], dry_run=dry_run)
        fields = dict(word.split("=", 1) for word in words[4:])
        if words[3] != "ok" or set(fields) - LINE_KEYS or len(fields) != len(words) - 4:
            return None
        applicable = fields.get("applicable")
        if applicable not in (None, "true", "false"):
            return None
        return Reading(read_at=read_at, used=float(fields["used"]), start=parse_stamp(fields["start"]),
                       resets=parse_stamp(fields["resets"]), value_kind=fields.get("kind", "used_percent"),
                       dry_run=dry_run,
                       resets_available=int(fields["free_resets"]) if "free_resets" in fields else None,
                       resets_applicable=None if applicable is None else applicable == "true",
                       resets_expire_at=parse_stamp(fields["free_expires"]) if "free_expires" in fields else None)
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


def mark(now: datetime, start: datetime, resets: datetime, target: float = 100) -> float:
    """Return the target-aware window mark (Fleet Budget, Window Mark for the Gate)."""
    share = target * (now - start).total_seconds() / (resets - start).total_seconds()
    return min(target, max(0.0, share))
