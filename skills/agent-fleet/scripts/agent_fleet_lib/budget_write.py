"""Build sourced records and enforce bounded calls (Fleet Budget: Writing Records)."""

from __future__ import annotations

import argparse
import math
import re
from datetime import datetime, timedelta, timezone
from typing import TextIO

from . import budget, budget_history, budget_records, cli_tolerance, meter, noidle_log
from .budget_record_rules import validate_record, valid_date
from .errors import FleetError
from .grant_cli import parse_until

_DURATION = re.compile(r"(\d+)([mhd])")
_TIMESTAMP_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})[Tt ]\d")


def _time(text: str, now: datetime, label: str, notes: TextIO) -> str:
    moment = parse_until(text, now)
    if moment is None:
        raise cli_tolerance.UsageError(
            f"argument {label}: invalid time {text!r}; use a timestamp or duration such as 24h")
    value = meter.fmt(moment)
    if value != text:
        cli_tolerance.note_default(notes, label, value)
    return value


def _until(text: str, now: datetime, pool: str, entries: list[str], notes: TextIO) -> str:
    if text != "reset" and not text.startswith("reset:"):
        return _time(text, now, "--until", notes)
    for line in reversed(meter.meter_lines(entries, pool)):
        reading = meter.parse_meter_text(noidle_log.strip_carried(line))
        if reading and reading.ok:
            value = meter.fmt(reading.resets)
            cli_tolerance.note_default(notes, "--until", value)
            return value
    raise FleetError(f"--until {text} needs a last readable METER reading of {pool}")


def _due(text: str, now: datetime, notes: TextIO) -> str:
    if not text.startswith("start+"):
        return _time(text, now, "--due", notes)
    duration = _DURATION.fullmatch(text.removeprefix("start+"))
    if duration:
        minutes = int(duration[1]) * {"m": 1, "h": 60, "d": 1440}[duration[2]]
        if not minutes % 60:
            value = f"start+{minutes // 60}h"
            if value != text:
                cli_tolerance.note_default(notes, "--due", value)
            return value
    raise cli_tolerance.UsageError("argument --due: invalid duration; start+<duration> must be a whole number of hours")


def _source(args: argparse.Namespace, caller: dict, now: datetime, notes: TextIO) -> dict:
    if args.source_date and not args.source:
        raise cli_tolerance.UsageError("--source-date needs --source with the operator's words")
    text = args.source
    if args.quartermaster_call:
        text = "quartermaster call"
    elif text is None:
        if caller["role"] != "operator":
            raise cli_tolerance.UsageError(
                "a pane caller must give --source with the operator's words or --quartermaster-call")
        text = "operator command line"
        cli_tolerance.note_default(notes, "--source", text)
    text = cli_tolerance.read_escaped_breaks("--source", text, notes)
    try:
        text = cli_tolerance.clean_text(text, notes, "--source")
    except ValueError as error:
        raise cli_tolerance.UsageError(f"argument --source: {error}") from error
    folded = cli_tolerance.fold_breaks(text)
    if folded != text:
        cli_tolerance.note_fix(notes, "folded --source line breaks to one line")
    if not folded or not folded.isprintable():
        raise cli_tolerance.UsageError("argument --source: invalid text; use nonempty printable text")
    day = _source_day(args.source_date, now, notes) if args.source_date else now.date().isoformat()
    if not args.source_date:
        cli_tolerance.note_default(notes, "--source-date", day)
    if not valid_date(day):
        raise cli_tolerance.UsageError("argument --source-date: invalid date; use a local date YYYY-MM-DD")
    return {"text": folded, "date": day}


def _source_day(text: str, now: datetime, notes: TextIO) -> str:
    """Read today, yesterday, or a timestamp as a local date, noting the change; any other text passes on."""
    offset = {"today": 0, "yesterday": 1}.get(text.strip().casefold())
    stamp = _TIMESTAMP_DAY.match(text.strip())
    if offset is not None:
        day = (now.date() - timedelta(days=offset)).isoformat()
    elif stamp:
        day = stamp[1]
    else:
        return text
    cli_tolerance.note_fix(notes, f"read --source-date {text} as {day}")
    return day


def _reset_pool(text: str, pool: dict, policy: dict) -> str:
    if not text.startswith("reset:"):
        return pool["name"]
    name = text.removeprefix("reset:")
    names = [item["name"] for item in budget.pools(policy)]
    if name not in names:
        raise cli_tolerance.UsageError(f"argument --until: invalid pool {name!r}; candidates: {', '.join(names)}")
    return name


def _overage(args: argparse.Namespace, pool: dict, record: dict) -> None:
    """Check the cap-only options (Fleet Budget, Writing Records)."""
    if args.stop_scope:
        record["stop_scope"] = args.stop_scope
    if args.warn is not None and (args.kind != "cap" or pool.get("unit", "percent") != "amount"):
        raise cli_tolerance.UsageError("--warn is only for a cap of an amount pool")
    if args.kind == "warn" and pool.get("unit", "percent") != "amount":
        raise cli_tolerance.UsageError("warn is only for an amount pool")


def warn_record(args: argparse.Namespace, cap: dict) -> dict:
    """Return the warn record that --warn appends beside its cap."""
    record = {key: value for key, value in cap.items() if key in ("pool", "scope", "until", "source", "set_by")}
    try:
        value = float(args.warn)
    except ValueError as error:
        raise cli_tolerance.UsageError(f"argument --warn: invalid number {args.warn!r}") from error
    if not math.isfinite(value):
        raise cli_tolerance.UsageError(f"argument --warn: invalid number {args.warn!r}")
    return {**record, "kind": "warn", "value": value}


def build(args: argparse.Namespace, pool: dict, caller: dict, now: datetime,
          *, notes: TextIO, entries: list[str], policy: dict) -> dict:
    """Normalise explicit arguments; never infer a source for a pane caller."""
    record = {"pool": pool["name"], "kind": args.kind, "scope": {},
              "source": _source(args, caller, now, notes), "set_by": caller}
    if args.value is not None:
        text = args.value.removesuffix("%")
        if text != args.value:
            cli_tolerance.note_fix(notes, f"read {args.value} as {text}")
        try:
            value = float(text)
        except ValueError as error:
            raise cli_tolerance.UsageError(
                f"argument value: invalid number {args.value!r}; use a finite number") from error
        if not math.isfinite(value):
            raise cli_tolerance.UsageError(f"argument value: invalid number {args.value!r}; use a finite number")
        record["value"] = value
    for key, value in (("fleet", args.scope_fleet), ("agent", args.agent), ("model", args.model),
                       ("effort", args.effort)):
        if value is not None:
            record["scope"][key] = value
    if args.until:
        record["until"] = _until(args.until, now, _reset_pool(args.until, pool, policy), entries, notes)
        if meter.parse_stamp(record["until"]) <= now:
            raise cli_tolerance.UsageError("argument --until: invalid expiry; use a time in the future")
    if args.due:
        record["due"] = _due(args.due, now, notes)
    if args.kind == "day-target":
        day = args.day or now.date().isoformat()
        if not args.day:
            cli_tolerance.note_default(notes, "--day", day)
        if not valid_date(day) or day < now.date().isoformat():
            raise cli_tolerance.UsageError("argument --day: invalid date; use today or a later local date YYYY-MM-DD")
        record["day"] = day
        end = datetime.fromisoformat(day) + timedelta(days=1)
        # Convert at that date, rather than carrying today's UTC offset across a DST transition.
        record["until"] = meter.fmt(end.astimezone(timezone.utc))
    elif args.day:
        raise cli_tolerance.UsageError("--day is only for day-target")
    _overage(args, pool, record)
    try:
        validate_record(record, pool)
    except FleetError as error:
        raise cli_tolerance.UsageError(str(error)) from error
    return record


def check_call(record: dict, records: list[dict], policy: dict, pool: dict, now: datetime,
               *, entries: list[str] | None = None) -> None:
    """Refuse an own call that requires the operator's words."""
    kind = record["kind"]
    if kind in ("hold", "cost-hint", "warn") or (kind == "grant" and not pool.get("money")):
        return
    limit = (policy.get("budget") or {}).get("small_adjustment_max_percent", 2)
    fleet = record["scope"].get("fleet")
    current, due = budget_records.effective_target(records, pool["name"], now, fleet=fleet,
                                                   unit=pool.get("unit", "percent"))
    if kind in ("target", "ceiling") and current is not None:
        if abs(record["value"] - current) <= limit and record.get("due") == due:
            return
    if kind == "day-target" and record["day"] == now.astimezone().date().isoformat():
        current_day = budget_history.computed_day(records, policy, pool, now, entries or [], fleet=fleet)
        if abs(record["value"] - current_day) <= limit:
            return
    raise FleetError("this quartermaster call requires --source with the operator's words")
