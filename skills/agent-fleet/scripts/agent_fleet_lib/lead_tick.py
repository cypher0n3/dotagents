"""One lead's tick: track its agents, evaluate reasons, check preconditions, and maybe deliver one wake."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from . import board, sender
from .degraded import DegradedStates
from .errors import ConfigFatal, FleetError
from .herdr import Herdr, HerdrUnavailable, Seat
from .kinds import ignore_patterns
from .reasons import HANG_REASONS, READY, WORKING, Found, Snapshot, evaluate, hang_window_open, stamp_cadence
from .screen import InputBox, draft_hash, is_compacting, read_input_box
from .tracking import Tracked, label, stall_check, track
from .wakefile import WakeBody, render, tidy_inbox, write_wake
from .wakelog import Entry
from .workroot import AGENT_FILES
from .watchlist import WatchEdit, edit_watch

HOUR = 3600


@dataclass
class Context:
    """Everything one lead's tick reads and writes besides its own state record."""

    fleet: str
    policy: dict
    kinds: dict[str, dict]
    seats: list[Seat]
    watch: dict[str, list[str]]
    reserved: frozenset[str]
    herdr: Herdr
    gate: sender.Gate
    decisions: sender.DecisionLog
    profiles: dict
    watch_path: Path
    now: float
    time: str
    degraded: DegradedStates
    degraded_warnings: list[str] = field(default_factory=list)
    noted: set[str] = field(default_factory=set)


def pane_entry(seat: Seat) -> str:
    """Return the hang watch entry that names a seat by its pane ID: pane:<pane id>."""
    return f"pane:{seat.pane}"


def scope(ctx: Context, lead: dict) -> list[Seat]:
    """Return the lead's agents: seats in its worker workspace plus its watched names and panes, never a lead."""
    watched = set(ctx.watch.get(lead["name"], []))
    return [seat for seat in ctx.seats if seat.name not in ctx.reserved
            and (seat.workspace == lead["worker_workspace_id"] or seat.name in watched
                 or pane_entry(seat) in watched)]


def watch_misses(ctx: Context, lead: dict, record: dict) -> list[str]:
    """Count consecutive misses of watched names in the live listing and drop a name after miss_ticks."""
    live = {seat.name for seat in ctx.seats} | {pane_entry(seat) for seat in ctx.seats}
    misses = record.setdefault("misses", {})
    warnings = []
    limit = int(ctx.policy["hang_watch"].get("miss_ticks", 3))
    for name in ctx.watch.get(lead["name"], []):
        if name in live:
            misses.pop(name, None)
            continue
        misses[name] = misses.get(name, 0) + 1
        warnings.append(f"watch-miss: {name} ({misses[name]}/{limit})")
        if misses[name] >= limit:
            keep = int((ctx.policy.get("backups") or {}).get("keep", 10))
            try:
                edit_watch(ctx.watch_path, WatchEdit("remove", lead["name"], name, datetime.fromtimestamp(ctx.now),
                                                     keep))
            except FleetError as error:
                warnings.append(f"watch-drop-failed: {name}: {error}")
                continue
            misses.pop(name)
            warnings.append(f"watch-drop: {name}")
    return warnings


def _stalled(ctx: Context, record: dict, agents: list[Tracked], warnings: list[str]) -> list[tuple[str, list[str]]]:
    """Return (label, evidence) for each working agent of a verified kind whose cleaned tail stopped changing."""
    stall = ctx.policy["stall"]
    found = []
    for agent in agents:
        kind = ctx.kinds.get(agent.kind) or {}
        if not kind.get("verified") or not (agent.state == WORKING or agent.fallback):
            continue
        try:
            tail = ctx.herdr.tail(agent.pane, stall["hash_lines"])
        except HerdrUnavailable as error:
            warnings.append(f"tail-unreadable: {agent.key}: {error}")
            continue
        if stall_check(record["agents"][agent.key], tail, ignore_patterns(kind), ctx.now, stall["seconds"]):
            found.append((label(agent.key, agent.pane), tail[-stall["evidence_lines"]:]))
    return found


def reads_blocked(ctx: Context, agent: Tracked) -> bool:
    """Return whether an idle or done agent's screen shows its kind's blocked_pattern, a gap herdr misreads.

    Examples: xorc's [GOAL BLOCK ...] status tag is reported as done; cursor's first-start Workspace Trust dialog
    is reported as idle.
    """
    pattern = (ctx.kinds.get(agent.kind) or {}).get("blocked_pattern")
    if not pattern or agent.state not in READY:
        return False
    try:
        screen = ctx.herdr.visible(agent.pane)
    except HerdrUnavailable:
        return False
    return any(re.search(pattern, line) for line in screen)


def snapshot(ctx: Context, lead: dict, record: dict, lead_seat: Seat, warnings: list[str]) -> Snapshot:
    """Read the board and the lead's agents into a Snapshot; a board read failure raises FleetError."""
    tasks = board.load_board(Path(lead["work_area"]) / ctx.policy["work"]["todos"])
    record["agents"], agents = track(record.get("agents") or {}, scope(ctx, lead), ctx.herdr.panes)
    agents = [replace(agent, state="blocked") if reads_blocked(ctx, agent) else agent for agent in agents]
    return Snapshot(now=ctx.now, tasks=tasks, lead_state=lead_seat.state,
                    workers_running=sum(1 for agent in agents if agent.state == WORKING and not agent.fallback),
                    stalled=_stalled(ctx, record, agents, warnings),
                    blocked_agents=[label(a.key, a.pane) for a in agents if a.state == "blocked"])


def pool_warning(ctx: Context, tasks: list[dict]) -> list[str]:
    """Return the pool-low warning when fewer than evergreen.min_units unstarted pool tasks exist."""
    count = sum(1 for task in tasks if board.is_unstarted_pool(task))
    minimum = ctx.policy["evergreen"]["min_units"]
    return [f"pool-low: {count} unstarted pool tasks, minimum {minimum}"] if count < minimum else []


def input_box(ctx: Context, seat: Seat) -> InputBox:
    """Read the lead's visible screen and classify its input box with the kind's TUI profile."""
    delivery = (ctx.kinds.get(seat.kind) or {}).get("delivery") or {}
    profile = ctx.profiles.get(delivery.get("tui") or seat.kind)
    return read_input_box(ctx.herdr.visible(seat.pane), profile)


def stuck_input(ctx: Context, lead: dict, record: dict, box: InputBox) -> list[Entry]:
    """Track a draft held for stuck_input_ticks ticks: open one decision-log card per draft, close it when empty."""
    stuck = record.setdefault("stuck", {})
    entries: list[Entry] = []
    if box.empty and stuck.get("key"):
        _close_stuck(ctx, lead, stuck, entries, sender.BOX_EMPTY)
    if not box.draft:
        stuck.pop("hash", None)
        stuck.pop("ticks", None)
        return entries
    digest = draft_hash(box.draft)
    stuck["ticks"] = stuck.get("ticks", 0) + 1 if stuck.get("hash") == digest else 1
    stuck["hash"] = digest
    key = _card_key(ctx, lead, digest)
    if stuck["ticks"] >= ctx.policy["prompting"]["stuck_input_ticks"] and stuck.get("key") != key:
        if stuck.get("key") and not _close_stuck(ctx, lead, stuck, entries, sender.DRAFT_CHANGED):
            return entries
        entries += _ensure_fleet_log(ctx, lead)
        code, _, err = ctx.decisions.open_card(lead["work_area"], key, lead["name"])
        if not code:
            stuck["key"] = key
        entries.append(_card_entry(ctx, lead, "stuck-input", code, err))
    return entries


def _close_stuck(ctx: Context, lead: dict, stuck: dict, entries: list[Entry], reason: str) -> bool:
    """Close the recorded stuck-input card; forget its key only when the close succeeds, so a failure retries."""
    code, _, err = ctx.decisions.close_card(lead["work_area"], stuck["key"], reason)
    entries.append(_card_entry(ctx, lead, "stuck-input-cleared", code, err))
    if code:
        return False
    del stuck["key"]
    return True


def _record_state(ctx: Context, lead: dict, change: Callable[..., None], *args: str) -> list[Entry]:
    """Apply a degraded-state change; an event log that cannot be read or written is an error entry, never a stop."""
    try:
        change(*args)
    except FleetError as error:
        return [Entry(time=ctx.time, decision="error", lead=lead["name"],
                      skip_reason=f"degraded state not recorded in the event log: {error}")]
    return []


def _ensure_fleet_log(ctx: Context, lead: dict) -> list[Entry]:
    """Create the work area's fleet decision log with init --fleet when it is missing, and log the outcome."""
    path = ctx.decisions.fleet_log(lead["work_area"])
    what = f"fleet decision log init failed for lead {lead['name']}"
    if path.is_file():
        return _record_state(ctx, lead, ctx.degraded.leave, "leader-wake", what)
    code, _, err = ctx.decisions.init_log(lead["work_area"])
    if code:
        detail = f"exit {code}: {err.strip()}" if err.strip() else f"exit {code}"
        return [Entry(time=ctx.time, decision="error", lead=lead["name"], reasons=["stuck-input"],
                      skip_reason=f"decision-log init --fleet exited {code}: {err.strip()}; create {path} with "
                                  f"AGENT_WORK_ROOT={lead['work_area']} decision_log.py init --fleet"),
                *_record_state(ctx, lead, ctx.degraded.enter, "leader-wake", what, detail)]
    return [*_record_state(ctx, lead, ctx.degraded.leave, "leader-wake", what),
            Entry(time=ctx.time, decision="skip", lead=lead["name"], reasons=["stuck-input"],
                  skip_reason=f"decision-log-init: created the fleet decision log {path}")]


def _card_key(ctx: Context, lead: dict, digest: str) -> str:
    return f"leader-wake:{ctx.fleet}:{lead['name']}:stuck-input:{digest}"


def _card_entry(ctx: Context, lead: dict, reason: str, code: int, err: str) -> Entry:
    if not code:
        return Entry(time=ctx.time, decision="skip", lead=lead["name"], reasons=["stuck-input"], skip_reason=reason)
    return Entry(time=ctx.time, decision="error", lead=lead["name"], reasons=["stuck-input"],
                 skip_reason=f"decision-log exited {code}: {err.strip()}")


# A working lead is woken too: every supported agent queues or steers a message it gets while working.
WAKEABLE = READY | {WORKING}


def precondition_skip(ctx: Context, seat: Seat, box: InputBox, found: Found, *, record: dict,
                      warnings: list[str]) -> str:
    """Return why the lead may not be woken now, or an empty string when every precondition holds."""
    if seat.state not in WAKEABLE:
        return f"lead-{seat.state}"
    if not box.empty:
        return f"input-unverified:{box.unverified}" if box.unverified else "input-not-empty"
    kind = ctx.kinds.get(seat.kind) or {}
    compacting = is_compacting(ctx.herdr.tail(seat.pane, ctx.policy["stall"]["hash_lines"]),
                               kind.get("compacting", ""))
    if compacting:
        return "compacting"
    if compacting is None and seat.name not in ctx.noted:
        ctx.noted.add(seat.name)
        warnings.append("compacting-unverified")
    if not found.substantive():
        return "no-reason"
    return _pacing_skip(ctx, record, found)


def _pacing_skip(ctx: Context, record: dict, found: Found) -> str:
    """Apply the cooldown, then max_prompts_per_hour, which hang reasons skip: their own window paces them."""
    prompting = ctx.policy["prompting"]
    record["wakes"] = [stamp for stamp in record.get("wakes") or [] if ctx.now - stamp < HOUR]
    if ctx.now - float(record.get("last_wake", 0)) < prompting["cooldown_seconds"]:
        return "cooldown"
    hang = any(reason.split(":", 1)[0] in HANG_REASONS for reason in found.reasons)
    if not hang and len(record["wakes"]) >= prompting["max_prompts_per_hour"]:
        return "rate-limit"
    return ""


@dataclass
class Wake:
    """One wake about to be delivered."""

    found: Found
    body: WakeBody
    running: int


def ping_path(path: Path) -> str:
    """Return the wake file path relative to its work root, the folder holding agent_files/, else absolute."""
    for parent in path.parents:
        if parent.name == AGENT_FILES:
            return str(path.relative_to(parent.parent))
    return str(path)


def deliver(ctx: Context, lead: dict, record: dict, seat: Seat, wake: Wake) -> Entry:
    """Write the wake file, sweep stale wakes, send the fixed one-line ping, and classify the result."""
    inbox = Path(lead["inbox"])
    prompting = ctx.policy["prompting"]
    tidy_inbox(inbox, ctx.now, prompting["wake_file_ttl_seconds"], prompting["wake_file_retention_days"], True)
    ctx.gate.sweep(lead["name"])
    path = write_wake(inbox, ctx.now, render(wake.body, ctx.policy.get("prompt") or {}))
    line = f"WAKE {ping_path(path)}: {', '.join(wake.found.reasons)}"
    result = ctx.gate.prompt(lead["name"], line, ctx.kinds.get(seat.kind) or {})
    entry = Entry(time=ctx.time, decision="wake", lead=lead["name"], reasons=wake.found.reasons,
                  send={"exit": result.code, "kept": result.kept, "tier": result.tier},
                  wake_file=str(path), warnings=wake.body.warnings, alarm=wake.body.alarm)
    if result.outcome == sender.DELIVERED:
        _record_delivery(record, wake, ctx.now)
        return entry
    path.unlink(missing_ok=True)
    if result.kept:
        ctx.gate.drop(result.message_id)
    if result.outcome == sender.FATAL:
        raise ConfigFatal(f"herdr_send.py exited {result.code} for lead {lead['name']}: {result.detail}")
    if result.outcome == sender.LEAD_MISSING:
        _lead_missing(record, ctx)
    entry.decision, entry.wake_file, entry.alarm = "skip", "", ""
    entry.skip_reason = f"send-{result.outcome}: exit {result.code}: {result.detail}"
    return entry


def _record_delivery(record: dict, wake: Wake, now: float) -> None:
    record["last_wake"] = now
    record["wakes"] = [*(record.get("wakes") or []), now]
    stamp_cadence(record.setdefault("clock", {}), wake.found, now)
    record["pending_running"] = wake.running if "work-pending" in wake.found.reasons else None


def _lead_missing(record: dict, ctx: Context) -> None:
    """Back off from a missing lead: start at tick_seconds and double up to an hour."""
    delay = min(max(float(record.get("missing_delay", 0)) * 2, ctx.policy["tick_seconds"]), HOUR)
    record.update(missing_delay=delay, missing_until=ctx.now + delay)


def under_dispatch(record: dict, found: Found, running: int) -> str:
    """Return under-dispatch when this and the previous wake both fire work-pending with no more workers running."""
    previous = record.get("pending_running")
    if "work-pending" in found.reasons and previous is not None and running <= previous:
        return "under-dispatch"
    return ""


def find_lead(ctx: Context, lead: dict) -> Seat | None:
    """Return the lead's seat by name in its workspace."""
    for seat in ctx.seats:
        if seat.name == lead["name"] and seat.workspace == lead["workspace_id"]:
            return seat
    return None


def run_lead(ctx: Context, lead: dict, record: dict) -> list[Entry]:
    """Run one lead's tick and return its log entries."""
    if ctx.now < float(record.get("missing_until", 0)):
        return [Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason="lead-missing (backoff)")]
    seat = find_lead(ctx, lead)
    if seat is None:
        _lead_missing(record, ctx)
        return [Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason="lead-missing")]
    record.pop("missing_delay", None)
    record.pop("missing_until", None)
    warnings = watch_misses(ctx, lead, record)
    try:
        return _assess_and_wake(ctx, lead, record, seat, warnings)
    except ConfigFatal:
        raise
    except FleetError as error:
        return [Entry(time=ctx.time, decision="error", lead=lead["name"], skip_reason=str(error), warnings=warnings)]


def _assess_and_wake(ctx: Context, lead: dict, record: dict, seat: Seat, warnings: list[str]) -> list[Entry]:
    """Read the lead's world, check the preconditions, and deliver a wake; a read failure raises FleetError."""
    snap = snapshot(ctx, lead, record, seat, warnings)
    warnings += pool_warning(ctx, snap.tasks) + ctx.degraded_warnings
    clock = record.setdefault("clock", {})
    hang_open = hang_window_open(clock, ctx.now, ctx.policy["hang_watch"]["min_minutes_between_wakes"])
    if not hang_open and (snap.stalled or snap.blocked_agents):
        warnings.append("hang-batched: stall and blocked reasons wait for hang_watch.min_minutes_between_wakes")
    found = evaluate(snap, ctx.policy, clock, hang_open)
    box = input_box(ctx, seat)
    entries = stuck_input(ctx, lead, record, box)
    skip = precondition_skip(ctx, seat, box, found, record=record, warnings=warnings)
    if skip:
        return [*entries, Entry(time=ctx.time, decision="skip", lead=lead["name"], reasons=found.reasons,
                                skip_reason=skip, warnings=warnings)]
    alarm = under_dispatch(record, found, snap.workers_running)
    body = WakeBody(reasons=found.reasons, evidence=found.evidence, board_blocked=found.board_blocked,
                    duties=found.duties, running_review=found.running_review, warnings=warnings, alarm=alarm)
    return [*entries, deliver(ctx, lead, record, seat, Wake(found, body, snap.workers_running))]
