"""Record validation and repair schema (Fleet Budget: Budget Records, Writing Records)."""

from __future__ import annotations

import math
import re
from datetime import date

from .errors import FleetError
from .grants import is_word
from .meter import parse_stamp

KINDS = ("target", "day-target", "cap", "ceiling", "grant", "hold", "cost-hint", "warn")
POOL_KINDS = ("target", "day-target", "cap", "ceiling", "warn")
RELATIVE_DUE = re.compile(r"start\+(\d+)h")
_STRING = {"type": "string", "minLength": 1}
_SCOPE = {"type": "object", "additionalProperties": False, "properties": {
    "fleet": _STRING, "agent": _STRING, "model": {"type": "array", "items": _STRING},
    "effort": _STRING}}
PROPERTIES = {"id": _STRING, "pool": _STRING, "kind": {"enum": list(KINDS)}, "value": {"type": "number"},
              "scope": _SCOPE, "until": _STRING, "due": _STRING, "day": _STRING,
              "source": {"type": "object", "required": ["text", "date"], "additionalProperties": False,
                         "properties": {"text": _STRING, "date": _STRING}},
              "set_by": {"type": "object", "required": ["role", "name", "pane"],
                         "additionalProperties": False, "properties": {
                             "role": {"enum": ["quartermaster", "admiral", "operator"]},
                             "name": _STRING, "pane": _STRING}}, "set_at": _STRING, "supersedes": _STRING,
              "stop_scope": {"enum": ["all"]}}
RECORD_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["id", "pool", "kind", "scope", "source", "set_by", "set_at"], "properties": PROPERTIES}
SCHEMA = {"type": "object", "required": ["records"], "additionalProperties": False,
          "properties": {"records": {"type": "array", "items": RECORD_SCHEMA}}}


def valid_date(value: str) -> bool:
    """Return whether value is a local date in the written form."""
    try:
        return date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        return False


def validate_record(record: dict, pool: dict) -> None:
    """Refuse a record that violates a kind's rules before appending or reading it."""
    kind = record.get("kind")
    if kind not in KINDS:
        raise FleetError(f"unknown kind {kind!r}; candidates: {', '.join(KINDS)}")
    if not is_word(record.get("pool", "")):
        raise FleetError("pool must be one printable word")
    _value_scope(record)
    _dates(record, pool)
    if "stop_scope" in record and kind != "cap":
        raise FleetError("stop_scope is only for a cap")


def _value_scope(record: dict) -> None:
    kind = record["kind"]
    value = record.get("value")
    if kind == "hold":
        if "value" in record:
            raise FleetError("hold takes no value")
    elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise FleetError(f"{kind} requires a finite numeric value")
    scope = record.get("scope", {})
    allowed = {"fleet"} if kind in POOL_KINDS else {"fleet", "agent", "model", "effort"}
    if not isinstance(scope, dict) or set(scope) - allowed:
        raise FleetError(f"{kind} scope candidates: {', '.join(sorted(allowed))}")
    for key, item in scope.items():
        words = item if key == "model" and isinstance(item, list) else [item]
        if (key == "model" and not isinstance(item, list)) or not words or not all(
                isinstance(word, str) and is_word(word) for word in words):
            raise FleetError(f"invalid scope {key}; use printable names, with a model list")
    if kind == "cost-hint" and len(scope.get("model", [])) != 1:
        raise FleetError("cost-hint scope must name exactly one model")


def _dates(record: dict, pool: dict) -> None:
    kind = record["kind"]
    if kind in ("grant", "hold", "day-target") and "until" not in record:
        raise FleetError(f"{kind} requires until")
    if kind == "day-target":
        if pool.get("unit", "percent") != "percent" or not valid_date(record.get("day")):
            raise FleetError("day-target requires a local day and a percent pool")
    elif "day" in record:
        raise FleetError(f"{kind} takes no day")
    if "due" in record:
        if kind not in ("target", "ceiling") or pool.get("unit", "percent") != "percent":
            raise FleetError("due is only for a target or ceiling on a percent pool")
        due = record["due"]
        if not isinstance(due, str) or (not RELATIVE_DUE.fullmatch(due) and not _timestamp(due)):
            raise FleetError("due must be a UTC timestamp or start+<hours>h")
    for key in ("until", "set_at"):
        if key in record and not _timestamp(record[key]):
            raise FleetError(f"{key} must be a UTC timestamp")


def _timestamp(value: str) -> bool:
    try:
        parse_stamp(value)
        return True
    except (ValueError, TypeError):
        return False
