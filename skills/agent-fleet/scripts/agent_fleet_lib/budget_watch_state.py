"""Watch state and repair (Fleet Budget: Tool and Files, Delivery Book, Dry Run)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import TextIO

from . import file_repair, schema_lite
from .errors import FleetError
from .lockfile import locked
from .meter import parse_stamp
from .tools import FLEET_BUDGET
from .yamlio import atomic_write, dump_file, plain

NUMBER = {"type": "number"}
TEXT = {"type": "string"}
SAMPLE = {"type": "object", "required": ["used", "read_at", "window"], "additionalProperties": False,
          "properties": {"used": NUMBER, "read_at": TEXT, "window": TEXT, "target": NUMBER, "day_target": NUMBER,
                         "spent": NUMBER}}
ALERT = {"type": "object", "required": ["day", "kind", "pool", "window", "scope", "line", "values", "text",
                                        "recipients", "outcomes", "complete", "logged", "inbox"],
         "additionalProperties": False,
         "properties": {**{key: TEXT for key in ("day", "kind", "pool", "window", "scope", "text")},
                        "line": {"type": ["number", "null"]}, "values": {"type": "object"},
                        "recipients": {"type": "array", "items": TEXT}, "workers": {"type": "array", "items": TEXT},
                        "worker_text": TEXT,
                        "outcomes": {"type": "object", "additionalProperties": TEXT},
                        **{key: {"type": "boolean"} for key in ("complete", "logged", "inbox")}}}
MARKER = {"type": "object", "additionalProperties": False, "required": ["day", "window"],
          "properties": {"day": TEXT, "window": TEXT}}
POOL = {"type": "object", "additionalProperties": False,
        "properties": {"last_sample": SAMPLE, "down": {"type": "boolean"},
                       "failures": {"type": "integer", "minimum": 0},
                       "book": {"type": "object", "additionalProperties": ALERT},
                       "amount_markers": {"type": "object", "additionalProperties": MARKER}}}
SCHEMA = {"type": "object", "required": ["pools"], "additionalProperties": False,
          "properties": {"pools": {"type": "object", "additionalProperties": POOL},
                         "notes": {"type": "array", "items": TEXT}}}


def _check(data: object) -> str | None:
    errors = list(schema_lite.iter_errors(plain(data), SCHEMA))
    if errors:
        return str(errors[0])
    for pool in data["pools"].values():
        try:
            if "last_sample" in pool:
                parse_stamp(pool["last_sample"]["read_at"])
            for marker in pool.get("amount_markers", {}).values():
                datetime.strptime(marker["day"], "%Y-%m-%d")
            for alert in pool.get("book", {}).values():
                datetime.strptime(alert["day"], "%Y-%m-%d")
        except ValueError:
            return "watch state requires ISO dates and sample timestamps"
    return None


REPAIR = file_repair.Kind(lock=locked, write=lambda data, path: atomic_write(path, dump_file(data, FLEET_BUDGET)),
                          schema=SCHEMA, check=_check, timestamp_keys=frozenset(("read_at",)))


def load(path: Path, notes: TextIO, dry_run: bool) -> dict:
    """Repair only unambiguous drift, refusing a damaged book rather than forgetting deliveries."""
    try:
        data = file_repair.load_repaired(path, REPAIR, "fleet-budget watch", notes, dry_run=dry_run)
    except FileNotFoundError:
        return {"pools": {}}
    error = _check(data)
    if error:
        raise FleetError(f"{path}: {error}; restore the tool's last write")
    return plain(data)


def prune(state: dict, day: str) -> None:
    """Retain today and yesterday, and each pool's latest sample and outage state."""
    yesterday = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).date().isoformat()
    for pool in state["pools"].values():
        # A window marker is observed again today while its window remains the last known one.
        window = pool.get("last_sample", {}).get("window")
        markers = pool.setdefault("amount_markers", {})
        for marker in markers.values():
            if marker["window"] == window:
                marker["day"] = day
        pool["amount_markers"] = {key: marker for key, marker in markers.items()
                                  if marker["day"] in (day, yesterday)}
        pool["book"] = {key: alert for key, alert in pool.get("book", {}).items()
                        if alert["day"] in (day, yesterday)}


def save(path: Path, state: dict) -> None:
    """Atomically publish a complete validated tick while its lifetime lock is held."""
    error = _check(state)
    if error:
        raise FleetError(error)
    atomic_write(path, dump_file(state, FLEET_BUDGET))
