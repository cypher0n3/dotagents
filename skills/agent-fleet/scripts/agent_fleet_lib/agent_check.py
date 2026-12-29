"""Live agent checks and registration (docs/specs/fleet-config.md, Agent Tool and Detected Agents)."""

from __future__ import annotations

from pathlib import Path

from . import agent_live, cli_tolerance, detected_agents, fleet_config, herdr, kinds, yaml_lite
from .agent_target import Api
from .errors import FleetError
from .herdr import Seat

CHECK_DIFFERS = 3
FAULTS = {"unlisted", "wrong_kind", "wrong_home", "unmapped"}


def run(io, fleet: str, api: Api, show_all: bool = False) -> int:
    fleet_config.load(io.env, io.cwd, notes=io.err)
    config, _path, document = api.loaded(io)
    entries = api.entries(document)
    merged = kinds.load_kinds(config.kinds)
    client = herdr.Herdr(io.herdr_run or herdr.subprocess_runner)
    raw = client.agents()
    config = detected_agents.sync(config, raw, env=io.env, fleet=fleet, herdr=client, notes=io.err)
    found = agent_live.seats(io, merged, reported=raw)
    if config.entries != entries:
        entries = config.entries
    config.ensure_agents(io.err, dry_run=True)
    problems = api.problems(config, entries, io, fleet)
    problems.extend(config.lane_problems(missing_ok=True, unmapped_ok=True))
    if problems:
        raise FleetError("; ".join(problems))
    rows = _differences(config, entries, found) + _unmapped(config, entries)
    _write(io, rows, show_all)
    return CHECK_DIFFERS if any(row["result"] in FAULTS for row in rows) else 0


def _write(io, rows: list[dict], show_all: bool) -> None:
    """Write the faults first, the fine rows counted, and the summary line (spec: Agent-Friendly Output)."""
    shown, fine = cli_tolerance.output.triage(rows, lambda row: row["result"] in FAULTS, lambda row: row["result"],
                                              show_all)
    document: dict = {"differences": shown}
    if fine:
        document["fine"] = fine
    fine_rows = sum(fine.values())
    line = cli_tolerance.output.summary(f"{len(rows) - fine_rows} differences need a fix",
                                        0 if show_all else fine_rows)
    cli_tolerance.output.emit(f"{yaml_lite.dumps(document)}{line}\n", io.out, io.err, "fleet_agents.py", io.env)


def _differences(config, entries: dict, found: list[Seat]) -> list[dict]:
    rows: list[dict] = []
    seen: set[str] = set()
    by_name = {seat.name.casefold(): seat for seat in found}
    known = {name.casefold() for name in entries}
    for name, entry in entries.items():
        seat = by_name.get(name.casefold())
        kind = str(entry.get("kind", ""))
        if seat is None:
            rows.append(_difference(name, "not_running", kind))
            continue
        seen.add(seat.pane)
        if seat.kind.casefold() != kind.casefold():
            rows.append(_difference(name, "wrong_kind", kind))
        if not seat.cwd or Path(seat.cwd).resolve() != config.planned_home(name).resolve():
            rows.append(_difference(name, "wrong_home", kind))
    for seat in found:
        if seat.pane in seen or not seat.name or seat.name.casefold() in known:
            continue
        inferred = config.infer_agent(Path(seat.cwd)) if seat.cwd else None
        if not inferred:
            continue
        label = seat.name if inferred.casefold() in known else inferred
        rows.append(_difference(label, "unlisted", seat.kind))
    return rows


def _unmapped(config, entries: dict) -> list[dict]:
    """Return one row for each agent folder with no map entry (R-FLEET-212)."""
    known = {name.casefold() for name in entries}
    return [{**_difference(name, "unmapped", "KIND"), "folder": str(home)}
            for name, home in config.agents() if name.casefold() not in known]


def _difference(name: str, result: str, kind: str) -> dict:
    command = {"not_running": f"agent launch {name}", "wrong_kind": f"agent relaunch {name}",
               "wrong_home": f"agent relaunch {name}",
               "unlisted": f"entry add {name} --purpose TEXT --kind {kind}",
               "unmapped": f"entry add {name} --purpose TEXT --kind {kind}"}[result]
    return {"name": name, "result": result, "command": command, "model": "unverified", "effort": "unverified"}
