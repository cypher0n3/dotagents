"""Host-wide records of live seats, pruned against herdr on every read (Backend Capacity)."""

from __future__ import annotations

from pathlib import Path

from . import yaml_lite, yamlio
from .errors import FleetError


def live_rows(path: Path, live, required: tuple[str, ...], label: str, *, write: bool, key,
              tool: yaml_lite.Tool) -> list[dict]:
    """Read a `seats:` record of live agents, refuse bad or duplicate rows, and prune rows whose seat is gone."""
    if not path.exists():
        return []
    data = yamlio.plain_mapping(yamlio.load_mapping(path))
    rows = data.get("seats")
    if not isinstance(rows, list):
        raise FleetError(f"invalid {label} record {path}")
    if any(not isinstance(row, dict) or
           any(not isinstance(row.get(name), str) or not row[name] for name in required) for row in rows):
        raise FleetError(f"invalid {label} record {path}")
    keys = [key(row) for row in rows]
    if len(keys) != len(set(keys)):
        raise FleetError(f"duplicate {label}s in {path}")
    if live is None:
        return rows
    names = {seat.name.casefold() for seat in live}
    pruned = [row for row in rows if row["agent"].casefold() in names]
    if write and pruned != rows:
        yamlio.write_checked(path, {"seats": pruned}, tool)
    return pruned
