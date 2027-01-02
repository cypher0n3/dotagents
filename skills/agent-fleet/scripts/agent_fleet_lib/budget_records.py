"""Append-only host store and effective rules (Fleet Budget: Tool and Files, Budget Records, Writing Records)."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, file_repair, schema_lite
from .budget_record_rules import KINDS, RELATIVE_DUE, SCHEMA, validate_record, valid_date
from .errors import FleetError
from .lockfile import locked
from .meter import fmt, parse_stamp
from .paths import state_home
from .tools import FLEET_BUDGET
from .yamlio import atomic_write, dump_file, plain

__all__ = ["KINDS", "validate_record"]


def state_directory(env: Mapping[str, str], home: Path) -> Path:
    """Return the host-wide quartermaster state directory."""
    return state_home(env, home) / "quartermaster"


def active(records: list[dict], now: datetime, *, pool: str | None = None,
           fleet: str | None = None) -> list[dict]:
    """Return unexpired, unsuperseded records, including future day targets, in append order."""
    superseded = {record["supersedes"] for record in records if "supersedes" in record}
    return [record for record in records if record["id"] not in superseded
            and ("until" not in record or parse_stamp(record["until"]) > now)
            and (pool is None or record["pool"] == pool)
            and (fleet is None or record["scope"].get("fleet", fleet) == fleet)]


def scoped_to(records: list[dict], now: datetime, fleet: str) -> list[dict]:
    """Return the active records whose scope names fleet."""
    return [record for record in active(records, now) if record["scope"].get("fleet") == fleet]


def selected(records: list[dict], pool: str, kind: str, now: datetime, *, fleet: str | None = None,
             day: str | None = None) -> dict | None:
    """Return a pool rule, preferring the requested fleet's rule over the unscoped one."""
    matches = [record for record in active(records, now, pool=pool, fleet=fleet)
               if record["kind"] == kind and (day is None or record.get("day") == day)
               and (fleet is not None or "fleet" not in record["scope"])]
    scoped = [record for record in matches if record["scope"].get("fleet") == fleet]
    return (scoped or matches or [None])[-1]


def effective_target(records: list[dict], pool: str, now: datetime, *, fleet: str | None = None,
                     unit: str = "percent") -> tuple[float | None, str | None]:
    """Return the target and its own due time, without clamping a percent target."""
    for kind in ("ceiling", "target", *(("cap",) if unit == "amount" else ())):
        record = selected(records, pool, kind, now, fleet=fleet)
        if record:
            return record["value"], record.get("due")
    return (100 if unit == "percent" else None), None


def due_value(due: str | None) -> datetime | timedelta | None:
    """Convert the stored due form for the shared line calculation, retaining relative-window meaning."""
    if due is None:
        return None
    relative = RELATIVE_DUE.fullmatch(due)
    return timedelta(hours=int(relative[1])) if relative else parse_stamp(due)


def effective_cap(records: list[dict], pool: str, now: datetime, *, fleet: str | None = None) -> float | None:
    """Return the hard cap, or None."""
    record = selected(records, pool, "cap", now, fleet=fleet)
    return record["value"] if record else None


def day_target(records: list[dict], pool: str, day: str, now: datetime, *,
               fleet: str | None = None) -> float | None:
    """Return the override for this local day only, or None."""
    record = selected(records, pool, "day-target", now, fleet=fleet, day=day)
    return record["value"] if record else None


def _check(data: object) -> None:
    errors = list(schema_lite.iter_errors(plain(data), SCHEMA))
    if errors:
        raise FleetError(str(errors[0]))
    seen: dict[str, dict] = {}
    for record in data["records"]:
        validate_record(record, {"name": record["pool"]})
        if record["id"] in seen:
            raise FleetError(f"duplicate record id {record['id']}")
        _history(record, seen)
        prior = seen.get(record.get("supersedes"))
        keys = ("pool", "kind", "scope", "day")
        if "supersedes" in record and (not prior or any(record.get(key) != prior.get(key) for key in keys)):
            raise FleetError(f"{record['id']}: supersedes must name an earlier record of the same pool, kind, scope")
        if not valid_date(record["source"]["date"]) or not record["source"]["text"].isprintable():
            raise FleetError("source requires printable single-line text and a local date")
        seen[record["id"]] = record


def _history(record: dict, seen: dict[str, dict]) -> None:
    moment = parse_stamp(record["set_at"])
    base = f"{record['pool']}-{record['kind']}-{moment:%Y%m%dT%H%M%SZ}"
    if record["id"] != base and not re.fullmatch(re.escape(base) + r"-(?:[2-9]|[1-9][0-9]+)", record["id"]):
        raise FleetError(f"id must be {base}, with a sequence suffix for a same-second collision")
    if record["kind"] == "grant" or ("until" in record and parse_stamp(record["until"]) <= moment):
        return
    matches = [row for row in active(list(seen.values()), moment) if
               all(row[key] == record[key] for key in ("pool", "kind", "scope"))
               and row.get("day") == record.get("day")]
    if any(row["id"] != record.get("supersedes") for row in matches):
        raise FleetError("two rules for the same pool, kind, scope and day; name the superseded record")


def _repair_check(data: object) -> str | None:
    try:
        _check(data)
        return None
    except FleetError as error:
        return str(error)


REPAIR = file_repair.Kind(lock=locked, write=lambda data, path: atomic_write(path, dump_file(data, FLEET_BUDGET)),
                          schema=SCHEMA, check=_repair_check, timestamp_keys=frozenset(("until", "set_at", "due")),
                          timestamp_written=lambda value: value.startswith("start+") or (
                              cli_tolerance.parse_timestamp(value) is not None
                              and value.endswith("Z") and len(value) == 20))


def _stamped(record: dict, taken: set[str], now: datetime) -> dict:
    """Return the record with its time and the first free id for its pool, kind, and second, which joins taken."""
    base = f"{record['pool']}-{record['kind']}-{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
    identifier, sequence = base, 1
    while identifier in taken:
        sequence += 1
        identifier = f"{base}-{sequence}"
    taken.add(identifier)
    return {**record, "id": identifier, "set_at": fmt(now)}


class Store:
    """Serialize read/repair/append transactions with the shared file lock."""

    def __init__(self, path: Path, notes: TextIO) -> None:
        self.path = path
        self.notes = notes

    def load(self, *, missing_ok: bool = True, dry_run: bool = False) -> list[dict]:
        """Read records, saving the original and repairing unambiguous drift under the shared lock; dry_run only
        reports a repair."""
        return self._load(missing_ok=missing_ok, dry_run=dry_run)

    def _load(self, *, held: bool = False, missing_ok: bool = True, dry_run: bool = False) -> list[dict]:
        load = file_repair.load_held if held else file_repair.load_repaired
        try:
            data = load(self.path, REPAIR, "fleet-budget", self.notes, dry_run=dry_run)
            _check(data)
        except FileNotFoundError as error:
            if missing_ok:
                return []
            raise FleetError(f"cannot read {self.path}: the record store is missing") from error
        except OSError as error:
            raise FleetError(f"cannot read {self.path}: {error}") from error
        except FleetError as error:
            raise FleetError(f"{self.path}:1: {error}; fix that value or restore the tool's last write") from error
        return data["records"]

    def _append(self, make: Callable[[list[dict]], dict], now: datetime) -> dict:
        return self._append_all(lambda records: [make(records)], now)[0]

    def _append_all(self, make: Callable[[list[dict]], list[dict]], now: datetime) -> list[dict]:
        """Append every record make returns, in one locked write."""
        with locked(self.path):
            records = self._load(held=True)
            taken = {row["id"] for row in records}
            added = [_stamped(record, taken, now) for record in make(records)]
            data = {"records": [*records, *added]}
            _check(data)
            file_repair.schema_order(data, SCHEMA)
            atomic_write(self.path, dump_file(data, FLEET_BUDGET))
            return added

    def rename_fleet(self, old: str, new: str, now: datetime) -> list[dict]:
        """Append each active record of fleet old again for new, and end the old one (R-FLEET-234)."""
        def make(records: list[dict]) -> list[dict]:
            scoped = scoped_to(records, now, old)
            copies = [{key: value for key, value in {**record, "scope": {**record["scope"], "fleet": new}}.items()
                       if key != "supersedes"} for record in scoped]
            return [*copies, *({**record, "supersedes": record["id"], "until": fmt(now)} for record in scoped)]
        return self._append_all(make, now)

    def add(self, record: dict, now: datetime, *, check: Callable[[list[dict]], None] | None = None) -> dict:
        """Append, superseding the matching active rule except grants and other days' targets."""
        def make(records: list[dict]) -> dict:
            if check:
                check(records)
            matches = [row for row in active(records, now) if all(row[key] == record[key]
                       for key in ("pool", "kind", "scope")) and row.get("day") == record.get("day")]
            result = dict(record)
            if matches and record["kind"] != "grant":
                result["supersedes"] = matches[-1]["id"]
            return result
        return self._append(make, now)

    def end(self, identifier: str, now: datetime, caller: dict, kind: str | None = None) -> dict:
        """Append an immediately expired superseding record; pool/kind shorthand must be unique."""
        def make(records: list[dict]) -> dict:
            matches = [row for row in active(records, now) if
                       (row["pool"] == identifier and row["kind"] == kind if kind else row["id"] == identifier)]
            if len(matches) != 1:
                raise FleetError(f"end requires one active record; matching ids: "
                                 f"{', '.join(row['id'] for row in matches) or 'none'}")
            return {**matches[0], "supersedes": matches[0]["id"], "until": fmt(now), "set_by": caller}
        return self._append(make, now)
