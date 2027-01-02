"""Temporary-agent records: which fleet a live seat with no entry serves (R-FLEET-221).

Spec: Backend Capacity, Seats With No Entry. The record is local state, never fleet configuration.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from . import paths, seat_records, tools, yamlio
from .errors import FleetError
from .lockfile import locked

FILE = "temp-agents.yaml"


def record_path(env: Mapping[str, str], home: Path) -> Path:
    """Return the host-wide record beside backend-seats.yaml in the quartermaster's XDG state folder."""
    return paths.state_home(env, home) / "quartermaster" / FILE


def read(path: Path, live, *, write: bool = False) -> list[dict]:
    """Read the rows whose agent is live in the recorded pane; with write, remove the rest on disk.

    The caller holds the lock when writing. With live None, return every row unchanged.
    """
    rows = seat_records.live_rows(path, None, ("fleet", "agent", "pane", "started_at"), "temporary agent",
                                  write=False, key=lambda row: row["agent"].casefold(), tool=tools.FLEET_AGENTS)
    if live is None:
        return rows
    seats = {(seat.name.casefold(), seat.pane) for seat in live}
    kept = [row for row in rows if (row["agent"].casefold(), row["pane"]) in seats]
    if write and kept != rows:
        yamlio.write_checked(path, {"seats": kept}, tools.FLEET_AGENTS)
    return kept


def reading(env: Mapping[str, str], home: Path, live, *, prune: bool = True) -> list[dict]:
    """Read under the record lock, removing on disk every row whose seat is gone when live is known and prune is
    set; read-only `usage` passes prune=False and filters in memory."""
    path = record_path(env, home)
    if not path.exists():
        return []
    with locked(path):
        return read(path, live, write=prune and live is not None)


def record(env: Mapping[str, str], home: Path, fleet: str, agent: str, *, pane: str, live, now: float,
           allow_move: bool = False) -> dict:
    """Record agent in pane as fleet's temporary agent, replacing any earlier row for it, and return the new row.

    A live row for another fleet is refused under the same lock unless allow_move is set.
    """
    path = record_path(env, home)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"fleet": fleet, "agent": agent, "pane": pane,
           "started_at": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with locked(path):
        rows = read(path, live, write=True)
        other = next((item["fleet"] for item in rows if item["agent"].casefold() == agent.casefold()
                      and item["fleet"] != fleet), None)
        if other is not None and not allow_move:
            raise FleetError(f"{agent} is recorded for fleet {other}; only the quartermaster or the operator may "
                             "move it")
        rows = [item for item in rows if item["agent"].casefold() != agent.casefold()]
        yamlio.write_checked(path, {"seats": [*rows, row]}, tools.FLEET_AGENTS)
    return row
