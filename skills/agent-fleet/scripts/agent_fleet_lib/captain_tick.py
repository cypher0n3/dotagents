"""One captain's tick: track its agents, evaluate reasons, check preconditions, and maybe deliver one wake.

Spec: Fleet Monitor Daemon and Escalation Ladder. The operator cards a tick raises live in captain_cards.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from fleet_config import unique_named

from . import (backends, board, quartermaster_role, captain_capacity, captain_cards, captain_lookup, captain_spaces,
               fleet_config, fleet_scope, lifetimes, noidle, notify, paths, seat_names, sender, wake_delivery)
from .degraded import DegradedStates
from .errors import ConfigFatal, FleetError
from .herdr import Herdr, HerdrUnavailable, Seat
from .kinds import ignore_patterns
from .captain_cards import read_board, stuck_input
from .captain_find import find_captain, tab_labels, worker_conflict, worker_workspaces
from .reasons import HANG_REASONS, READY, WORKING, Found, Snapshot, evaluate, hang_window_open, stamp_cadence
from .screen import InputBox, is_compacting, read_input_box
from .server_instance import Instance
from .tracking import Tracked, label, stall_check, track
from .wakefile import WakeBody, one_line
from .wakelog import Entry
from .watchlist import WatchEdit, edit_watch, entries_for, entry_key

# The card helpers moved to captain_cards stay importable from here for existing callers.
BOARD_DEGRADED = captain_cards.BOARD_DEGRADED
BOARD_SKIP = captain_cards.BOARD_SKIP
BOARD_RECOVERED = captain_cards.BOARD_RECOVERED
board_card_key = captain_cards.board_card_key
ensure_fleet_log = captain_cards.ensure_fleet_log
notify_alert = captain_cards.notify_alert
notify_card = captain_cards.notify_card

HOUR = 3600
# A working captain is woken too: every supported agent queues or steers a message it gets while working.
WAKEABLE = READY | {WORKING}
# A lookup miss and a delivery miss back off apart: finding the captain clears only the lookup backoff.
LOOKUP_BACKOFF = ("missing_delay", "missing_until")
SEND_BACKOFF = ("send_missing_delay", "send_missing_until")


@dataclass
class Context:
    """Everything one captain's tick reads and writes besides its own state record."""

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
    event: Callable[[str], None]
    event_log: Path
    degraded_warnings: list[str] = field(default_factory=list)
    noted: set[str] = field(default_factory=set)
    outcome_checks: dict = field(default_factory=dict)
    pane_bad: dict[str, float] = field(default_factory=dict)
    captain_missing: dict[str, dict] = field(default_factory=dict)
    tabs: captain_lookup.TabLabels | None = None
    anchors: dict[str, dict] = field(default_factory=dict)
    rename_ok: bool = True
    instance: Instance | None = None
    workspace_rows: list[dict] | None = None
    workspace_error: str = ""
    worker_owners: captain_spaces.Owners | None = None
    instance_tried: dict[str, float] = field(default_factory=dict)
    renamed: dict[str, str] = field(default_factory=dict)
    registry_path: Path | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    fetch: backends.Fetch = backends.fetch_url
    notifier: notify.Notifier | None = None
    pending_wakes: dict[str, dict] = field(default_factory=dict)
    board: Path | None = None
    unresolved_wakes: list[str] = field(default_factory=list)
    capacity: captain_capacity.Capacity | None = None
    agent_entries: dict = field(default_factory=dict)
    configs: dict[str, tuple[fleet_config.FleetConfig, str | None]] = field(default_factory=dict)
    duty_role: str = ""


@dataclass
class Wake:
    """One wake about to be delivered."""

    found: Found
    body: WakeBody
    running: int
    retry_id: str = ""


def scope(ctx: Context, captain: dict) -> list[Seat]:
    """Return the captain's agents under fleet_scope.captain_scope, never a seat the captain lookup finds.

    A seat found as a captain by the fallback lookup is a captain too, so it is never tracked as a worker.
    """
    return fleet_scope.captain_scope(ctx.seats, captain, ctx.watch, ctx.reserved, captain_panes(ctx),
                                     workers=set(worker_workspaces(ctx, captain)[0]))


def captain_panes(ctx: Context) -> set[str]:
    """Return the panes the captain lookup finds for every captain in the policy."""
    panes = set()
    for item in ctx.policy["captains"]:
        try:
            found = find_captain(ctx, item)
        except FleetError:
            continue  # run_captain reports that captain's error; the others go on
        if found.seat:
            panes.add(found.seat.pane)
    return panes


def watch_misses(ctx: Context, captain: dict, record: dict) -> list[str]:
    """Count consecutive misses of watched names in the live listing and drop a name after miss_ticks."""
    live = {entry_key(seat.name) for seat in ctx.seats} | {fleet_scope.pane_entry(seat) for seat in ctx.seats}
    misses = record.setdefault("misses", {})
    warnings = []
    limit = ctx.policy["hang_watch"]["miss_ticks"]
    watched = lifetimes.watch_names(ctx.agent_entries, entries_for(ctx.watch, captain["name"]), captain["name"])
    for name in watched:
        key = unique_named(misses, name, error=FleetError) or name
        if entry_key(name) in live:
            misses.pop(key, None)
            continue
        misses[key] = misses.get(key, 0) + 1
        warnings.append(f"watch-miss: {name} ({misses[key]}/{limit})")
        warnings.append(rename_fix(ctx, name))
        if misses[key] >= limit:
            drop = WatchEdit("remove", captain["name"], name, datetime.fromtimestamp(ctx.now),
                             ctx.policy["backups"]["keep"])
            try:
                edit_watch(ctx.watch_path, drop)
            except FleetError as error:
                warnings.append(f"watch-drop-failed: {name}: {error}")
                continue
            misses.pop(key)
            warnings.append(f"watch-drop: {name}")
    return warnings


def rename_fix(ctx: Context, name: str) -> str:
    """Return the herdr rename fix for a watched entry missing by name; it never adds a pane to the watch list."""
    if name.startswith("pane:"):
        return captain_lookup.rename_fix(name, captain_lookup.Match("", []), ctx.rename_ok)
    found = captain_lookup.match(ctx.seats, name, captain_lookup.WATCH_SOURCES, tab_labels(ctx))
    return captain_lookup.rename_fix(name, found, ctx.rename_ok)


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


def snapshot(ctx: Context, captain: dict, record: dict, captain_seat: Seat, warnings: list[str], *,
             tasks: list[dict]) -> Snapshot:
    """Read the captain's agents into a Snapshot beside the board's tasks."""
    seats = scope(ctx, captain)
    elsewhere = {seat.pane for seat in ctx.seats} - {seat.pane for seat in seats}
    record["agents"], agents = track(record.get("agents") or {}, seats, ctx.herdr.panes, elsewhere,
                                     ctx.herdr.at_shell)
    agents = [replace(agent, state="blocked") if reads_blocked(ctx, agent) else agent for agent in agents]
    agents = lifetimes.hang_agents(ctx.agent_entries, agents, tasks)
    return Snapshot(now=ctx.now, tasks=tasks, captain_state=captain_seat.state,
                    workers_running=sum(1 for agent in agents if agent.state == WORKING and not agent.fallback),
                    stalled=_stalled(ctx, record, agents, warnings),
                    blocked_agents=[label(a.key, a.pane) for a in agents if a.state == "blocked"])


def pool_warning(ctx: Context, tasks: list[dict]) -> list[str]:
    """Return the pool-low warning when fewer than evergreen.min_units unstarted pool tasks exist."""
    count = sum(1 for task in tasks if board.is_unstarted_pool(task))
    minimum = ctx.policy["evergreen"]["min_units"]
    return [f"pool-low: {count} unstarted pool tasks, minimum {minimum}"] if count < minimum else []


def input_box(ctx: Context, seat: Seat) -> InputBox:
    """Read the captain's visible screen and classify its input box with the kind's TUI profile."""
    delivery = (ctx.kinds.get(seat.kind) or {}).get("delivery") or {}
    profile = ctx.profiles.get(delivery.get("tui") or seat.kind)
    return read_input_box(ctx.herdr.visible(seat.pane, ansi=True), profile)


def precondition_skip(ctx: Context, seat: Seat, box: InputBox, found: Found, *, record: dict,
                      warnings: list[str]) -> str:
    """Return why the captain may not be woken now, or an empty string when every precondition holds."""
    if seat.state not in WAKEABLE:
        return f"captain-{seat.state}"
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
    released = set(record.get("capacity_held") or []).intersection(found.reasons)
    if not released and ctx.now - float(record.get("last_wake", 0)) < prompting["cooldown_seconds"]:
        return "cooldown"
    hang = any(reason.split(":", 1)[0] in (*HANG_REASONS, noidle.VIOLATION) for reason in found.reasons)
    if not hang and len(record["wakes"]) >= prompting["max_prompts_per_hour"]:
        return "rate-limit"
    return ""


def deliver(ctx: Context, captain: dict, record: dict, seat: Seat, wake: Wake) -> Entry:
    """Deliver one wake, recording cooldown and backoff only from its classified outcome."""
    entry, result = wake_delivery.deliver(ctx, captain, record, seat, wake)
    if result.outcome == sender.DELIVERED:
        _record_delivery(record, wake, ctx.now)
        if captain["name"] in ctx.captain_missing:
            ctx.captain_missing[captain["name"]]["found"] = True
    elif result.outcome == sender.CAPTAIN_MISSING:
        _back_off(record, ctx, SEND_BACKOFF)
        note_missing(ctx, captain, [f"send-captain-missing: {one_line(result.detail)}"], send=True)
    return entry


def _record_delivery(record: dict, wake: Wake, now: float) -> None:
    """Record a delivered wake: end the send backoff, start the cooldown, count it, and stamp its cadences."""
    _clear_backoff(record, SEND_BACKOFF)
    if set(record.get("capacity_held") or []).intersection(wake.found.reasons):
        record.pop("capacity_held", None)
    record["last_wake"] = now
    record["wakes"] = [*(record.get("wakes") or []), now]
    stamp_cadence(record.setdefault("clock", {}), wake.found, now)
    record["pending_running"] = wake.running if "work-pending" in wake.found.reasons else None


def _back_off(record: dict, ctx: Context, keys: tuple[str, str]) -> None:
    """Back off from an unreachable captain: start at tick_seconds and double up to an hour or the outcome window."""
    delay = min(max(float(record.get(keys[0], 0)) * 2, ctx.policy["tick_seconds"]), HOUR, noidle.window(ctx.policy))
    record.update({keys[0]: delay, keys[1]: ctx.now + delay})


def _backing_off(record: dict, ctx: Context, keys: tuple[str, str]) -> bool:
    """Return whether the backoff named by keys still runs."""
    return ctx.now < float(record.get(keys[1], 0))


def _clear_backoff(record: dict, keys: tuple[str, str]) -> None:
    """End the backoff named by keys."""
    for key in keys:
        record.pop(key, None)


def under_dispatch(record: dict, found: Found, running: int) -> str:
    """Return under-dispatch when this and the previous wake both fire work-pending with no more workers running."""
    previous = record.get("pending_running")
    if "work-pending" in found.reasons and previous is not None and running <= previous:
        return "under-dispatch"
    return ""


def missing_reason(ctx: Context, captain: dict) -> str:
    """Return the captain-missing skip reason, naming the cause and the remedy."""
    name = captain["name"]
    workspace = ", ".join(captain_spaces.listed(captain, "workspace_label")) or captain["workspace_id"]
    remedy = (f"run herdr agent rename <pane> {name} on the captain's pane" if ctx.rename_ok
              else f"restart the captain's agent under the name {name}")
    return (f"captain-missing: herdr agent name {name} not found in workspace {workspace}; "
            f"{remedy}, or update captains[].name")


def note_missing(ctx: Context, captain: dict, warnings: list[str], send: bool = False) -> None:
    """Start or continue the captain's missing episode in memory, keeping this miss's warnings.

    A send miss marks the episode so that only a delivered wake, not a lookup, ends it.
    """
    episode = ctx.captain_missing.setdefault(captain["name"], {"since": ctx.now})
    episode.update(found=False, warnings=warnings, send=send)


def tab_warnings(ctx: Context) -> list[str]:
    """Return the degraded warning for a tab list that this tick could not read, else nothing."""
    return [f"degraded: herdr tab list unreadable: {ctx.tabs.error}"] if ctx.tabs and ctx.tabs.error else []


def run_captain(ctx: Context, captain: dict, record: dict) -> list[Entry]:
    """Run one captain's tick and return its log entries; the lookup runs every tick, backoff spaces only wakes."""
    conflict = worker_conflict(ctx, captain)
    if conflict:
        return [Entry(time=ctx.time, decision="error", captain=captain["name"], skip_reason=conflict)]
    restored = seat_names.restore(ctx, captain)
    try:
        lookup = find_captain(ctx, captain)
    except FleetError as error:
        if isinstance(error, ConfigFatal):
            raise
        return [Entry(time=ctx.time, decision="error", captain=captain["name"], skip_reason=str(error))]
    lookup = replace(lookup, warnings=restored + lookup.warnings + worker_workspaces(ctx, captain)[1])
    seat = lookup.seat
    noidle.note_pane(ctx, captain["name"], seat is not None and seat.state not in noidle.HUNG_STATES)
    if seat is None:
        warnings = lookup.warnings + tab_warnings(ctx)
        note_missing(ctx, captain, warnings)
        if _backing_off(record, ctx, LOOKUP_BACKOFF):
            return [Entry(time=ctx.time, decision="skip", captain=captain["name"],
                          skip_reason="captain-missing (backoff)",
                          warnings=warnings)]
        _back_off(record, ctx, LOOKUP_BACKOFF)
        return [Entry(time=ctx.time, decision="skip", captain=captain["name"], skip_reason=missing_reason(ctx, captain),
                      warnings=warnings)]
    if lookup.anchor is not None:
        ctx.anchors[captain["name"]] = lookup.anchor
    _clear_backoff(record, LOOKUP_BACKOFF)
    if _backing_off(record, ctx, SEND_BACKOFF):
        return [Entry(time=ctx.time, decision="skip", captain=captain["name"],
                      skip_reason="send-captain-missing (backoff)")]
    # Finding the captain ends a lookup-miss episode; a send-miss episode waits for a delivered wake (note_missing).
    if not (ctx.captain_missing.get(captain["name"]) or {}).get("send", True):
        ctx.captain_missing[captain["name"]]["found"] = True
    warnings = lookup.warnings + watch_misses(ctx, captain, record)
    warnings += tab_warnings(ctx)
    try:
        return _assess_and_wake(ctx, captain, record, seat, warnings)
    except FleetError as error:
        if isinstance(error, ConfigFatal):
            raise
        if isinstance(error, HerdrUnavailable):
            noidle.note_pane(ctx, captain["name"], False)
        return [Entry(time=ctx.time, decision="error", captain=captain["name"],
                      skip_reason=str(error), warnings=warnings)]


def _assess_and_wake(ctx: Context, captain: dict, record: dict, seat: Seat, warnings: list[str]) -> list[Entry]:
    """Read the captain's world, check the preconditions, and deliver a wake; a read failure raises FleetError."""
    tasks, entries = read_board(ctx, captain, record, warnings)
    if tasks is None:
        return entries
    snap = snapshot(ctx, captain, record, seat, warnings, tasks=tasks)
    warnings += pool_warning(ctx, snap.tasks) + board.malformed_tag_warnings(snap.tasks) + ctx.degraded_warnings
    clock = record.setdefault("clock", {})
    hang_open = hang_window_open(clock, ctx.now, ctx.policy["hang_watch"]["min_minutes_between_wakes"])
    if not hang_open and (snap.stalled or snap.blocked_agents):
        warnings.append("hang-batched: stall and blocked reasons wait for hang_watch.min_minutes_between_wakes")
    ctx.capacity = captain_capacity.read(ctx, warnings)
    cap = captain_capacity.working_cap(ctx.policy, snap.workers_running)
    full = ctx.capacity.full or bool(cap)
    snap = replace(snap, full=full)
    found = evaluate(snap, ctx.policy, clock, hang_open)
    captain_capacity.hold(ctx.capacity, found, record, warnings, cap)
    check = ctx.outcome_checks.get(captain["name"]) or {}
    if check.get("violation"):
        found.evidence.append(f"Missed outcome: {check['reason']}")
    box = input_box(ctx, seat)
    entries += stuck_input(ctx, captain, record, box)
    skip = precondition_skip(ctx, seat, box, found, record=record, warnings=warnings)
    if skip:
        return [*entries, Entry(time=ctx.time, decision="skip", captain=captain["name"], reasons=found.reasons,
                                skip_reason=skip, warnings=warnings, focused=seat.focused)]
    alarm = "" if full else under_dispatch(record, found, snap.workers_running)
    section = captain_capacity.section(ctx, found, warnings, snap.workers_running)
    role_holder = quartermaster_role.single_fleet_captain(ctx.policy, ctx.env, paths.user_home(ctx.env))
    coord_label = captain["name"] if (role_holder or "").casefold() == captain["name"].casefold() else ""
    body = WakeBody(reasons=found.reasons, evidence=found.evidence, board_blocked=found.board_blocked,
                    duties=found.duties, running_review=found.running_review, warnings=warnings, alarm=alarm,
                    backends=section, quartermaster_role=coord_label)
    body.backlog_review = found.backlog_review
    body.no_idle_reminder = bool(check.get("violation"))
    wake = Wake(found, body, snap.workers_running)
    entry = deliver(ctx, captain, record, seat, wake)
    if entry.decision == "wake":
        entries += noidle.record_captain_wake(
            ctx, captain["name"], found.reasons, entry.wake_id, snap.tasks,
            retry_id=wake.retry_id, eligible=not full and
            snap.workers_running < ctx.policy["gates"]["min_other_agents_working"])
    return [*entries, entry]
