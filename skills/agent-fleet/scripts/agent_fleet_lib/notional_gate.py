"""Gate rules (Agent Fleet: Notional Work Gate; Fleet Budget: Notional Work Gate Changes, Cost Hints)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path

from . import (backend_allocation, backend_seats, backend_start, backends, paths, board, budget,
               budget_checkin, budget_records, cli_tolerance, grants, meter, noidle_log, wallclock)
from .errors import FleetError
from .noidle_outcome import NOTIONAL_TAG


@dataclass(frozen=True)
class Facts:
    """The seat facts the captain declares at gate time; the gate reads them from nothing else."""

    seat: str
    kind: str
    model: str
    effort: str
    pool: str | None = None


@dataclass
class GateIo:
    """Everything the gate reads and writes, injected so tests run offline."""

    policy: dict
    now: datetime
    local_time: time
    entries: Callable[[], list[str]]
    log_started: Callable[[], datetime | None]
    read_meter: Callable[[dict], meter.Reading]
    append: Callable[[str], None]
    tasks: Callable[[], list[dict]]
    env: Mapping[str, str] = field(default_factory=dict)
    registry_path: Path | None = None
    herdr_run: Callable[[list[str]], str] | None = None
    records: list[dict] = field(default_factory=list)
    fleet: str = ""
    resource: Callable[[], GateIo] | None = None


@dataclass(frozen=True)
class Decision:
    """The gate's answer."""

    allowed: bool
    reason: str
    grant_command: str | None = None
    cost_hint: float | None = None


class Denied(cli_tolerance.ToolError):
    """A rule ended the gate with a denial; the message is the reason."""

    def __init__(self, reason: str, grant_command: str | None = None) -> None:
        super().__init__(reason)
        self.grant_command = grant_command


def grant_request(pool: str) -> str:
    """Return the grant command a quartermaster would run for pool, for the captain to fill in and ask for."""
    return f"fleet-budget add grant {pool} <AMOUNT> --until <TIME> --quartermaster-call"


def _is_local(io: GateIo, name: str) -> bool:
    """Return whether the named agent's entry counts as local (R-FLEET-052, R-FLEET-137)."""
    registry: list[dict] | None = None
    if io.registry_path is not None:
        try:
            registry = backends.load_registry(io.registry_path)
        except FleetError:
            registry = None
    entry = backends.agent_entry(io.env, io.policy, name)
    if entry is None or registry is None:
        return False
    wanted = backend_allocation.candidates(entry, registry)
    local = [item for item in registry if item["name"] in wanted and item["type"] == "local"]
    if not local:
        return False
    fleet = io.env.get("FLEET_MONITOR_FLEET", "")
    holders = list((io.policy.get("backends") or {}).get("holders") or [fleet])
    checked = backend_allocation.checked(entry, registry, holders)
    live = backend_start.listing(io.herdr_run) if checked or len(wanted) > 1 else []
    home = paths.user_home(io.env)
    records = backend_seats.reading(io.env, home, live)
    selected = backend_start.select(io.env, home, io.policy, fleet, {name: entry}, name=name,
                                    registry=registry, live=live, records=records)
    return backends.local_backend({"backend": selected}, registry) is not None


def _pool(policy: dict, facts: Facts) -> dict:
    """Rule 2: a cloud seat names a pool that exists."""
    if facts.pool is None:
        raise Denied("cloud seat names no pool")
    if not any(pool["name"] == facts.pool for pool in budget.pools(policy)):
        raise Denied(f"unknown pool {facts.pool}")
    return budget.find_pool(policy, facts.pool)


def _no_grant_limits(io: GateIo, pool: dict) -> dict:
    """Rule 4: without a grant, money pools, pools with no allowance, and quiet hours are denied."""
    command = grant_request(pool["name"])
    if pool.get("money"):
        raise Denied(f"money pool {pool['name']} needs a grant", command)
    allowance = budget.effective_allowance(pool)
    if allowance is None:
        raise Denied(f"pool {pool['name']} has no allowance and no grant", command)
    if wallclock.in_quiet_hours(io.policy["budget"].get("quiet_hours"), io.local_time):
        raise Denied("quiet hours: notional work needs a grant", command)
    return allowance


def _read(io: GateIo, pool: dict, grant: grants.Grant | None) -> meter.Reading:
    """Rule 5: read the meter now and record the reading, since the gate decides."""
    reading = io.read_meter(pool)
    io.append(meter.meter_text(pool["name"], reading))
    if not reading.ok:
        if grant is not None:
            raise Denied(f"meter unreadable ({reading.error}): the grant cannot start")
        raise Denied(f"meter unreadable: {reading.error}")
    return reading


def _cheap(facts: Facts, allowance: dict | None, grant: grants.Grant | None) -> None:
    """Rule 6: the declared model and effort must be listed; a grant naming models replaces the list."""
    if grant is not None and grant.models:
        if facts.model not in grant.models:
            raise Denied(f"model {facts.model} is not among the grant's models")
        return
    listed = (allowance or {}).get("cheap_models") or []
    if not any(entry["model"] == facts.model and entry.get("effort", facts.effort) == facts.effort
               for entry in listed):
        raise Denied(f"model {facts.model} at effort {facts.effort} is not in the pool's cheap_models")


def _grant_line(io: GateIo, grant: grants.Grant, reading: meter.Reading) -> float:
    """Rule 7 with a grant: the line is the GRANT-START baseline plus the amount."""
    base = grants.baseline(io.entries(), grant)
    if base is None:
        if grants.rotated_out(io.log_started(), grant):
            raise Denied("the grant's GRANT-START line rotated out of the log: the grant counts as spent")
        io.append(grants.grant_start_text(grant, reading.read_at, reading.used))
        base = reading.used
    return base + grant.amount


def _allowance_line(io: GateIo, pool: str, allowance: dict, reading: meter.Reading) -> float:
    """Rule 7 without a grant: the pace gate, then the reset-eve or mark line."""
    target, _ = budget_records.effective_target(io.records, pool, io.now, fleet=io.fleet)
    mark = meter.mark(io.now, reading.start, reading.resets, target)
    if reading.used - mark > budget.over_pace_percent(io.policy):
        raise Denied(f"over pace: used {meter.number(reading.used)} against mark {mark:.1f}")
    reserve = allowance["reserve_percent"]
    hours = allowance["reset_eve_hours"]
    if hours and (reading.resets - io.now).total_seconds() <= hours * 3600:
        return target - reserve
    return mark - reserve / 100 * (100 - reading.used)


def running(tasks: list[dict], pool: str, is_local: Callable[[str], bool]) -> list[str]:
    """Return the assignee seat names of in-progress notional tasks that count as running on pool."""
    seats = []
    for task in tasks:
        tags, malformed = board.tags_of(task)
        if board.status(task) != "in_progress" or not (malformed or NOTIONAL_TAG in tags):
            continue
        seat = str(task.get("claimed_by") or board.assignee_name(task))
        if f"budget:{pool}" in tags:
            seats.append(seat)
        elif not any(tag.startswith("budget:") for tag in tags) and not (seat and is_local(seat)):
            seats.append(seat)
    return seats


def _running(io: GateIo, pool: str) -> list[str]:
    """Keep the gate's I/O adapter around the shared board-snapshot rule."""
    return running(io.tasks(), pool, lambda seat: _is_local(io, seat))


def _starts(entries: list[str], pool: str) -> dict[str, tuple[datetime, float, str, str]]:
    """Return each seat's latest NOTIONAL-START on pool with its time, usage, model and effort; skip malformed lines."""
    found = {}
    for text in map(meter.event_text, entries):
        words = noidle_log.strip_carried(text).split(" ")
        if len(words) != 8 or words[:2] != ["NOTIONAL-START", pool] or not words[7].startswith("used="):
            continue
        try:
            found[words[2]] = (meter.parse_stamp(words[6]), float(words[7][len("used="):]), words[4], words[5])
        except ValueError:
            continue
    return found


def _resets_at(entries: list[str], pool: str, read_at: datetime) -> datetime | None:
    """Return resets_at from the pool's METER line read at read_at, the reading behind a NOTIONAL-START."""
    for text in meter.meter_lines(entries, pool):
        reading = meter.parse_meter_text(text)
        if reading is not None and reading.ok and reading.read_at == read_at:
            return reading.resets
    return None


def _burn(io: GateIo, pool: str, allowance: dict | None, reading: meter.Reading, line: float) -> None:
    """Rule 8: allow one seat when none runs, else project one more check period of burn below the line."""
    seats = _running(io, pool)
    if not seats:
        return
    entries = io.entries()
    starts = _starts(entries, pool)
    if any(seat not in starts for seat in seats):
        raise Denied("burn check not passed: a running notional task has no NOTIONAL-START line")
    start_at, start_used, _, _ = min(starts[seat] for seat in seats)
    if _resets_at(entries, pool, start_at) != reading.resets:
        raise Denied("burn check not passed: the pool reset since the check started")
    minutes = (allowance or budget.ALLOWANCE_DEFAULTS)["burn_check_minutes"]
    if (io.now - start_at).total_seconds() < minutes * 60:
        raise Denied(f"burn check not passed: under {minutes} minutes of burn measured")
    burn = max(reading.used - start_used, 0.0) or 1.0
    burn /= len(seats)
    hours = (io.now - start_at).total_seconds() / 3600
    models = {(starts[seat][2], starts[seat][3]) for seat in seats}
    rate = max(reading.used - start_used, 0.0) / len(seats) / hours
    for model, effort in sorted(models):
        io.append(f"BURN {pool} {model} {effort} {meter.number(rate)}")
    if reading.used + burn * (len(seats) + 1) >= line:
        raise Denied(f"burn check: another seat would reach the line {line:.1f}")


def matching(io: GateIo, facts: Facts, kind: str) -> list[dict]:
    """Match active seat rules, preferring fleet rules over unscoped rules of that kind."""
    matches = []
    for row in budget_records.active(io.records, io.now, pool=facts.pool, fleet=io.fleet):
        scope = row["scope"]
        if row["kind"] == kind and scope.get("agent", facts.seat) == facts.seat \
                and facts.model in scope.get("model", [facts.model]) \
                and scope.get("effort", facts.effort) == facts.effort:
            matches.append(row)
    scoped = [row for row in matches if row["scope"].get("fleet") == io.fleet]
    return scoped or matches


def _decide(io: GateIo, facts: Facts) -> str:
    """Apply the rules in order and return why the seat is allowed; a denial raises Denied."""
    pool = _pool(io.policy, facts)
    holds = matching(io, facts, "hold")
    if holds:
        raise Denied(f"hold {holds[0]['id']} until {holds[0]['until']}")
    grant = grants.find_grant(matching(io, facts, "grant"))
    allowance = budget.effective_allowance(pool) if grant else _no_grant_limits(io, pool)
    reading = _read(io, pool, grant)
    _cheap(facts, allowance, grant)
    line = _grant_line(io, grant, reading) if grant else _allowance_line(io, pool["name"], allowance, reading)
    if reading.used >= line:
        raise Denied(f"used {meter.number(reading.used)} is at or past the line {line:.1f}")
    _burn(io, pool["name"], allowance, reading, line)
    io.append(grants.notional_start_text(pool["name"], (facts.seat, facts.kind, facts.model, facts.effort),
                                         reading.read_at, reading.used))
    return f"under grant {grant.id}" if grant else "within the allowance"


def _hint(io: GateIo, facts: Facts) -> float | None:
    """Select a matching manual hint, else reuse the shared learned median."""
    if facts.pool is None:
        return None
    matches = matching(io, facts, "cost-hint")
    if matches:
        return matches[-1]["value"]
    hints = budget_checkin.hints({"name": facts.pool}, [], io.entries(), io.now)
    return next((row["value"] for row in hints if row["model"] == facts.model
                 and row["effort"] == facts.effort), None)


def decide(io: GateIo, facts: Facts) -> Decision:
    """Run the gate for one declared seat and show the cost hint on every answer."""
    try:
        if _is_local(io, facts.seat):
            return Decision(True, "local seat")
        if io.resource is not None:
            io = io.resource()
        try:
            reason = _decide(io, facts)
            return Decision(True, reason, cost_hint=_hint(io, facts))
        except Denied as denial:
            return Decision(False, str(denial), denial.grant_command, _hint(io, facts))
    except FleetError as error:
        return Decision(False, f"cannot decide: {error}")
