"""Read-only cross-fleet capacity view for `fleet_backends.py usage` (R-FLEET-144, R-FLEET-145)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import backends, board, cli_tolerance, fleet_config, fleet_scope, herdr as herdr_mod, kinds
from .errors import FleetError
from .herdr import Herdr, HerdrUnavailable
from .policy import PolicyStore, board_path
from .watchlist import load_watch
from .yamlio import dump_yaml

UNKNOWN = "unknown"


@dataclass
class FleetSnapshot:
    """One fleet's read-only capacity facts: holders, assignments, live seats, and ready tasks."""

    name: str
    holders: list[str]
    assignments: dict[str, str] | None
    seats: list[backends.SeatView] | None
    ready_tasks: int | str


def _ready_count(tasks: list[dict], policy: dict) -> int:
    statuses = list(policy["work"]["statuses"])
    assignee_kinds = list(policy["work"]["assignee_kinds"])
    closed = {str(task.get("id")) for task in tasks if not board.is_open(task) and task.get("id") is not None}
    ready = 0
    for task in board.actionable(tasks, statuses, assignee_kinds):
        if board.status(task) != "pending":
            continue
        deps = list(task.get("depends_on") or []) + list(task.get("blocked_by") or [])
        if any(str(dep) not in closed for dep in deps):
            continue
        ready += 1
    return ready


def _fleet_ready_tasks(env: Mapping[str, str], policy: dict) -> int | str:
    total = 0
    seen_boards: set[Path] = set()
    for captain in policy["captains"]:
        root = Path(captain["work_area"])
        try:
            cfg = fleet_config.load(env, root, work_root=root)
            path = board_path(policy, cfg)
            if path in seen_boards:
                continue
            seen_boards.add(path)
            total += _ready_count(board.load_board(path), policy)
        except cli_tolerance.ToolError:
            return UNKNOWN
    return total


def _fleet_seats(env: Mapping[str, str], store: PolicyStore, policy: dict, live_seats: list[herdr_mod.Seat] | None
                 ) -> tuple[dict[str, str] | None, list[backends.SeatView] | None]:
    """Return the fleet's assignments and agents under the daemon's rule, each None when unreadable."""
    try:
        watch = load_watch(store.hang_watch_path(policy))
    except FleetError:
        return None, None
    reserved = fleet_scope.reserved_names(policy)
    scoped = [(captain, fleet_scope.captain_scope(live_seats or [], captain, watch, reserved))
              for captain in policy["captains"]]
    found = fleet_scope.assignments(lambda work_area: backends.work_area_entries(env, work_area), scoped, reserved)
    seats = None if live_seats is None else fleet_scope.unique_seats(scoped)
    return (None if found.errors else found.backends), seats


def _snapshot(env: Mapping[str, str], fleet_name: str, directory: Path,
              live_seats: list[herdr_mod.Seat] | None) -> FleetSnapshot:
    store = PolicyStore(directory)
    try:
        pol = store.load_valid()
    except FleetError:
        return FleetSnapshot(fleet_name, [fleet_name], None, None, UNKNOWN)
    holders = list((pol.get("backends") or {}).get("holders") or [fleet_name])
    assignments, seats = _fleet_seats(env, store, pol, live_seats)
    return FleetSnapshot(
        name=fleet_name,
        holders=holders,
        assignments=assignments,
        seats=seats,
        ready_tasks=_fleet_ready_tasks(env, pol),
    )


def _working_on(snapshot: FleetSnapshot, backend_name: str) -> int | str:
    if snapshot.seats is None or snapshot.assignments is None:
        return UNKNOWN
    working = backends.working_count([seat for seat in snapshot.seats
                                      if snapshot.assignments.get(seat.name.casefold()) == backend_name])
    return UNKNOWN if working is None else working


def _local_load_fields(backend: dict, fetch: backends.Fetch) -> dict:
    load_cfg = backend.get("load")
    if backends.local_backend({"backend": backend["name"]}, [backend]) is None or not load_cfg:
        return {}
    reading = backends.read_load(backend, fetch, backends.DEFAULT_TIMEOUT_SECONDS)
    if load_cfg.get("kind") == "ollama_ps":
        return {"load": UNKNOWN, "models_loaded": UNKNOWN if reading is None else int(reading)}
    if reading is None:
        return {"load": UNKNOWN}
    value: int | float = int(reading) if reading == int(reading) else reading
    return {"load": value}


def _backend_row(backend: dict, snapshots: list[FleetSnapshot], fetch: backends.Fetch) -> dict:
    row: dict = {
        "name": backend["name"],
        "type": backend["type"],
        "status": backend["status"],
    }
    if "notes" in backend:
        row["notes"] = backend["notes"]
    row["lanes"] = backend["lanes"]
    row.update(_local_load_fields(backend, fetch))

    fleet_rows: list[dict] = []
    total_working: int | str = 0
    for snap in snapshots:
        limit = backends.lane_limit(backend, snap.holders)
        working = _working_on(snap, backend["name"])
        if not isinstance(working, int):
            total_working = UNKNOWN
            spare: int | str | None = UNKNOWN
        else:
            if isinstance(total_working, int):
                total_working += working
            spare = max(0, limit - working) if limit is not None else None
        fleet_rows.append({
            "fleet": snap.name,
            "limit": limit,
            "working": working,
            "spare": spare,
            "ready_tasks": snap.ready_tasks,
        })
    row["working"] = total_working
    row["spare"] = max(0, backend["lanes"] - total_working) if isinstance(total_working, int) else UNKNOWN
    row["fleets"] = fleet_rows
    return row


def _unassigned_summary(snapshots: list[FleetSnapshot]) -> dict[str, int | str] | None:
    if any(snap.seats is None or snap.assignments is None for snap in snapshots):
        return {"total": UNKNOWN, "working": UNKNOWN}
    total = 0
    working = 0
    for snap in snapshots:
        if snap.seats is None or snap.assignments is None:
            continue
        for seat in snap.seats:
            if seat.name.casefold() not in snap.assignments:
                total += 1
                if seat.state == "working":
                    working += 1
    return {"total": total, "working": working} if total else None


def _load_live_seats(herdr: Herdr) -> list[herdr_mod.Seat] | None:
    try:
        merged_kinds = kinds.load_kinds(None)
        return herdr_mod.seats(herdr.agents(), merged_kinds)
    except (HerdrUnavailable, FleetError):
        return None


def render_usage(paths: list[Path], fleets: list[tuple[str, Path, str | None]], env: Mapping[str, str], *,
                 herdr: Herdr, fetch: backends.Fetch, tag_registry: bool = False) -> tuple[int, str]:
    """Return (exit_code, YAML text) for `fleet_backends.py usage` without writing anything.

    fleets holds each fleet's name, policy directory and policy error. Rows carry their registry path when
    tag_registry is set; an unreadable registry is a warning, or the whole result when it is the only one.
    """
    live_seats = _load_live_seats(herdr)
    snapshots = [_snapshot(env, name, directory, live_seats) for name, directory, _error in fleets]
    rows: list[dict] = []
    warnings: list[str] = []
    for path in paths:
        try:
            registry = backends.load_registry(path)
        except FleetError as error:
            if len(paths) == 1:
                return 1, dump_yaml({"backends": UNKNOWN, "error": str(error)})
            warnings.append(f"registry {path}: {error}")
            continue
        for backend in registry:
            row = _backend_row(backend, snapshots, fetch)
            if tag_registry:
                row["registry"] = str(path)
            rows.append(row)
    result: dict = {"backends": rows}
    unassigned = _unassigned_summary(snapshots)
    if unassigned is not None:
        result["unassigned"] = unassigned
    warnings.extend(f"fleet {name}: {error}" for name, _directory, error in fleets if error is not None)
    if warnings:
        result["warnings"] = warnings
    return 0, dump_yaml(result)
