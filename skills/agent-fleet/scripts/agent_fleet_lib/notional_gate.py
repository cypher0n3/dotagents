"""The notional-work gate: rules 1 through 8 in order, the first decision ending it (spec: Notional Work Gate)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path

from . import backends, board, budget, cli_tolerance, grants, meter, wallclock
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


@dataclass(frozen=True)
class Decision:
    """The gate's answer."""

    allowed: bool
    reason: str
    grant_command: str | None = None


class Denied(cli_tolerance.ToolError):
    """A rule ended the gate with a denial; the message is the reason."""

    def __init__(self, reason: str, grant_command: str | None = None) -> None:
        super().__init__(reason)
        self.grant_command = grant_command


def grant_request(pool: str) -> str:
    """Return the grant command a quartermaster would run for pool, for the captain to fill in and ask for."""
    return f"fleet-monitor-policy grant add {pool} <AMOUNT> --until <TIME>"


def _is_local(io: GateIo, name: str) -> bool:
    """Return whether the named agent's entry counts as local (R-FLEET-052, R-FLEET-137)."""
    registry: list[dict] | None = None
    if io.registry_path is not None:
        try:
            registry = backends.load_registry(io.registry_path)
        except FleetError:
            registry = None
    return backends.agent_backend(io.env, io.policy, name, registry) is not None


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


def _allowance_line(io: GateIo, allowance: dict, reading: meter.Reading) -> float:
    """Rule 7 without a grant: the pace gate, then the reset-eve or mark line."""
    mark = meter.mark(io.now, reading.start, reading.resets)
    if reading.used - mark > budget.over_pace_percent(io.policy):
        raise Denied(f"over pace: used {meter.number(reading.used)} against mark {mark:.1f}")
    reserve = allowance["reserve_percent"]
    hours = allowance["reset_eve_hours"]
    if hours and (reading.resets - io.now).total_seconds() <= hours * 3600:
        return 100.0 - reserve
    return mark - reserve / 100 * (100 - reading.used)


def _running(io: GateIo, pool: str) -> list[str]:
    """Return the assignee seat names of in-progress notional tasks that count as running on pool."""
    seats = []
    for task in io.tasks():
        tags, malformed = board.tags_of(task)
        if board.status(task) != "in_progress" or not (malformed or NOTIONAL_TAG in tags):
            continue
        seat = str(task.get("claimed_by") or board.assignee_name(task))
        if f"budget:{pool}" in tags:
            seats.append(seat)
        elif not any(tag.startswith("budget:") for tag in tags) and not (seat and _is_local(io, seat)):
            seats.append(seat)
    return seats


def _starts(entries: list[str], pool: str) -> dict[str, tuple[datetime, float]]:
    """Return each seat's latest NOTIONAL-START on pool as (read_at, used); malformed lines are skipped."""
    found = {}
    for text in map(meter.event_text, entries):
        words = text.split(" ")
        if len(words) != 8 or words[:2] != ["NOTIONAL-START", pool] or not words[7].startswith("used="):
            continue
        try:
            found[words[2]] = (meter.parse_stamp(words[6]), float(words[7][len("used="):]))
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
    start_at, start_used = min(starts[seat] for seat in seats)
    if _resets_at(entries, pool, start_at) != reading.resets:
        raise Denied("burn check not passed: the pool reset since the check started")
    minutes = (allowance or budget.ALLOWANCE_DEFAULTS)["burn_check_minutes"]
    if (io.now - start_at).total_seconds() < minutes * 60:
        raise Denied(f"burn check not passed: under {minutes} minutes of burn measured")
    burn = max(reading.used - start_used, 0.0) or 1.0
    burn /= len(seats)
    if reading.used + burn * (len(seats) + 1) >= line:
        raise Denied(f"burn check: another seat would reach the line {line:.1f}")


def _decide(io: GateIo, facts: Facts) -> str:
    """Apply the rules in order and return why the seat is allowed; a denial raises Denied."""
    if _is_local(io, facts.seat):
        return "local seat"
    pool = _pool(io.policy, facts)
    grant = grants.find_grant(io.policy, pool["name"], io.now)
    allowance = budget.effective_allowance(pool) if grant else _no_grant_limits(io, pool)
    reading = _read(io, pool, grant)
    _cheap(facts, allowance, grant)
    line = _grant_line(io, grant, reading) if grant else _allowance_line(io, allowance, reading)
    if reading.used >= line:
        raise Denied(f"used {meter.number(reading.used)} is at or past the line {line:.1f}")
    _burn(io, pool["name"], allowance, reading, line)
    io.append(grants.notional_start_text(pool["name"], (facts.seat, facts.kind, facts.model, facts.effort),
                                         reading.read_at, reading.used))
    return f"under grant {grant.id}" if grant else "within the allowance"


def decide(io: GateIo, facts: Facts) -> Decision:
    """Run the gate for one declared seat."""
    try:
        return Decision(True, _decide(io, facts))
    except Denied as denial:
        return Decision(False, str(denial), denial.grant_command)
    except FleetError as error:
        return Decision(False, f"cannot decide: {error}")
