"""Read-only cross-fleet capacity view for `fleet_backends.py usage` (R-FLEET-144, R-FLEET-145)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import backends, board, fleet_config, herdr as herdr_mod, kinds
from .errors import FleetError
from .herdr import Herdr, HerdrUnavailable
from .paths import config_dir, configured_fleets
from .policy import PolicyStore, board_path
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
    work = policy.get("work") or {}
    statuses = list(work.get("statuses") or ["pending", "in_progress"])
    assignee_kinds = list(work.get("assignee_kinds") or ["agent"])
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
    for captain in policy.get("captains") or []:
        if not isinstance(captain, dict):
            continue
        root = Path(str(captain.get("work_area", "")))
        try:
            cfg = fleet_config.load(env, root, work_root=root)
            path = board_path(policy, cfg)
            if path in seen_boards:
                continue
            seen_boards.add(path)
            total += _ready_count(board.load_board(path), policy)
        except (FleetError, fleet_config.FleetConfigError):
            return UNKNOWN
    return total


def _fleet_assignments(env: Mapping[str, str], policy: dict) -> dict[str, str] | None:
    assigned: dict[str, str] = {}
    for captain in policy.get("captains") or []:
        if not isinstance(captain, dict):
            continue
        entries, error = backends.work_area_entries(env, str(captain.get("work_area", "")))
        if error:
            return None
        for name, entry in entries.items():
            backend = backends.entry_backend(entry)
            if backend is not None:
                assigned[str(name).casefold()] = backend
    return assigned


def _fleet_live_seats(policy: dict, live_seats: list[herdr_mod.Seat] | None) -> list[backends.SeatView] | None:
    if live_seats is None:
        return None
    workspaces: set[str] = set()
    for captain in policy.get("captains") or []:
        if not isinstance(captain, dict):
            continue
        for key in ("workspace_id", "worker_workspace_id"):
            val = captain.get(key)
            if val:
                workspaces.add(str(val))
    seen: dict[str, backends.SeatView] = {}
    for seat in live_seats:
        if workspaces and seat.workspace not in workspaces:
            continue
        seen[seat.pane] = backends.SeatView(name=seat.name, kind=seat.kind, state=seat.state)
    return list(seen.values())


def _snapshot(env: Mapping[str, str], fleet_name: str, directory: Path,
              live_seats: list[herdr_mod.Seat] | None) -> FleetSnapshot:
    store = PolicyStore(directory)
    try:
        pol = store.load_valid()
    except FleetError:
        return FleetSnapshot(fleet_name, [fleet_name], None, None, UNKNOWN)
    holders = list((pol.get("backends") or {}).get("holders") or [fleet_name])
    return FleetSnapshot(
        name=fleet_name,
        holders=holders,
        assignments=_fleet_assignments(env, pol),
        seats=_fleet_live_seats(pol, live_seats),
        ready_tasks=_fleet_ready_tasks(env, pol),
    )


def _working_on(snapshot: FleetSnapshot, backend_name: str) -> int | str:
    if snapshot.seats is None or snapshot.assignments is None:
        return UNKNOWN
    return sum(
        1 for seat in snapshot.seats
        if seat.state == "working" and snapshot.assignments.get(seat.name.casefold()) == backend_name
    )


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


def render_usage(registry_path: Path, env: Mapping[str, str], home: Path, *,
                 herdr: Herdr, fetch: backends.Fetch, fleet_filter: str | None) -> tuple[int, str]:
    """Return (exit_code, YAML text) for `fleet_backends.py usage` without writing anything."""
    try:
        registry = backends.load_registry(registry_path)
    except FleetError as error:
        return 1, dump_yaml({"backends": UNKNOWN, "error": str(error)})

    live_seats = _load_live_seats(herdr)
    if fleet_filter:
        fleet_pairs = [(fleet_filter, config_dir(env, home, fleet_filter))]
    else:
        fleet_pairs = configured_fleets(env, home)
    snapshots = [_snapshot(env, name, directory, live_seats) for name, directory in fleet_pairs]

    result: dict = {"backends": [_backend_row(backend, snapshots, fetch) for backend in registry]}
    unassigned = _unassigned_summary(snapshots)
    if unassigned is not None:
        result["unassigned"] = unassigned
    return 0, dump_yaml(result)


def _load_live_seats(herdr: Herdr) -> list[herdr_mod.Seat] | None:
    try:
        merged_kinds = kinds.load_kinds(None)
        return herdr_mod.seats(herdr.agents(), merged_kinds)
    except (HerdrUnavailable, FleetError):
        return None


def render_usage_multi(fleet_paths: list[tuple[str, Path, Path | None, str | None]],
                       env: Mapping[str, str], *, herdr: Herdr, fetch: backends.Fetch) -> tuple[int, str]:
    """Render read-only usage across differing registry paths and/or invalid fleet policies without refusing."""
    live_seats = _load_live_seats(herdr)
    snapshots = [_snapshot(env, name, directory, live_seats) for name, directory, _path, _err in fleet_paths]
    seen_paths: list[Path] = []
    seen_resolved: set[Path] = set()
    for _name, _dir, path, _err in fleet_paths:
        if path is not None and path.resolve() not in seen_resolved:
            seen_resolved.add(path.resolve())
            seen_paths.append(path)
    tag_registry = len(seen_paths) > 1 or any(err is not None for _n, _d, _p, err in fleet_paths)
    rows: list[dict] = []
    warnings: list[str] = []
    for path in seen_paths:
        try:
            registry = backends.load_registry(path)
        except FleetError as error:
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
    for name, _dir, _path, err in fleet_paths:
        if err is not None:
            warnings.append(f"fleet {name}: {err}")
    if warnings:
        result["warnings"] = warnings
    return 0, dump_yaml(result)
