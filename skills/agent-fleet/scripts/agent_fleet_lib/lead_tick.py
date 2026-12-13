"""One lead's tick: track its agents, evaluate reasons, check preconditions, and maybe deliver one wake."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from . import backends, board, lead_lookup, noidle, notify, sender
from .lead_find import find_lead, tab_labels
from .degraded import DegradedStates
from .errors import ConfigFatal, FleetError
from .herdr import Herdr, HerdrUnavailable, Seat
from .server_instance import Instance
from .kinds import ignore_patterns
from .reasons import HANG_REASONS, READY, WORKING, Found, Snapshot, evaluate, hang_window_open, stamp_cadence
from .screen import InputBox, draft_hash, is_compacting, read_input_box
from .tracking import Tracked, label, stall_check, track
from .wakefile import WakeBody, one_line, render, stamp, tidy_inbox, write_wake
from .wakelog import Entry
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
    event: Callable[[str], None]
    event_log: Path
    degraded_warnings: list[str] = field(default_factory=list)
    noted: set[str] = field(default_factory=set)
    outcome_checks: dict = field(default_factory=dict)
    pane_bad: dict[str, float] = field(default_factory=dict)
    lead_missing: dict[str, dict] = field(default_factory=dict)
    tabs: lead_lookup.TabLabels | None = None
    anchors: dict[str, dict] = field(default_factory=dict)
    rename_ok: bool = True
    instance: Instance | None = None
    workspaces: dict[str, str] | None = None
    workspace_error: str = ""
    instance_tried: dict[str, float] = field(default_factory=dict)
    registry_path: Path | None = None
    fetch: backends.Fetch = backends.fetch_url
    notifier: notify.Notifier | None = None
    pending_wakes: dict[str, dict] = field(default_factory=dict)
    board: Path | None = None


def pane_entry(seat: Seat) -> str:
    """Return the hang watch entry that names a seat by its pane ID: pane:<pane id>."""
    return f"pane:{seat.pane}"


def scope(ctx: Context, lead: dict) -> list[Seat]:
    """Return the lead's agents: seats in its worker workspace plus its watched names and panes, never a lead.

    A seat found as a lead by the fallback lookup is a lead too, so it is never tracked as a worker.
    """
    watched = set(ctx.watch.get(lead["name"], []))
    leads = {found.seat.pane for found in (find_lead(ctx, item) for item in ctx.policy["leads"]) if found.seat}
    return [seat for seat in ctx.seats if seat.name not in ctx.reserved and seat.pane not in leads
            and (seat.workspace == lead["worker_workspace_id"] or seat.name in watched
                 or pane_entry(seat) in watched)]


def fleet_seats(ctx: Context) -> list[backends.SeatView]:
    """Return every lead's agents once each; herdr reports no model, so only name_pattern entries can match."""
    seen: dict[str, Seat] = {}
    for lead in ctx.policy["leads"]:
        seen.update((seat.pane, seat) for seat in scope(ctx, lead))
    return [backends.SeatView(name=seat.name, kind=seat.kind, state=seat.state) for seat in seen.values()]


def backend_section(ctx: Context, found: Found, warnings: list[str]) -> list[str]:
    """Return the Backends: section for a review wake; an unreadable registry adds a degraded warning instead."""
    if not ("backlog-review" in found.reasons or found.running_review) or not backends.local_entries(ctx.policy):
        return []
    try:
        if ctx.registry_path is None:
            raise FleetError("no backend registry path")
        registry = backends.load_registry(ctx.registry_path)
    except FleetError as error:
        _degraded(ctx.degraded.enter, str(error), warnings)
        warning = f"degraded: {backends.COMPONENT}: {backends.UNREADABLE}"
        if warning not in warnings:
            warnings.append(warning)
        return []
    _degraded(ctx.degraded.leave, "", warnings)
    return backends.section(backends.Reading(ctx.policy, ctx.fleet, registry, fleet_seats(ctx)), ctx.fetch,
                            warnings.append)


def _degraded(change: Callable[..., None], detail: str, warnings: list[str]) -> None:
    """Record the registry's degraded state; an event log that cannot be written becomes a warning."""
    args = (backends.COMPONENT, backends.UNREADABLE, detail) if detail else (backends.COMPONENT, backends.UNREADABLE)
    try:
        change(*args)
    except FleetError as error:
        warnings.append(f"degraded state not recorded in the event log: {error}")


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
        warnings.append(rename_fix(ctx, name))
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


def rename_fix(ctx: Context, name: str) -> str:
    """Return the herdr rename fix for a watched entry missing by name; it never adds a pane to the watch list."""
    if name.startswith("pane:"):
        return lead_lookup.rename_fix(name, lead_lookup.Match("", []), ctx.rename_ok)
    found = lead_lookup.match(ctx.seats, name, lead_lookup.WATCH_SOURCES, tab_labels(ctx))
    return lead_lookup.rename_fix(name, found, ctx.rename_ok)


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


def snapshot(ctx: Context, lead: dict, record: dict, lead_seat: Seat, warnings: list[str], *,
             tasks: list[dict]) -> Snapshot:
    """Read the lead's agents into a Snapshot beside the board's tasks."""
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
        entries += ensure_fleet_log(ctx, lead)
        code, _, err = ctx.decisions.open_card(lead["work_area"], key, lead["name"])
        if not code:
            stuck["key"] = key
            notify_card(ctx, key, lead, "the input box holds a stuck draft")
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


def notify_card(ctx: Context, key: str, lead: dict, reason: str, *, recovered: bool = False) -> None:
    """Send the one notification for a card just raised in the lead's fleet log, or for its episode's end."""
    where = str(ctx.decisions.fleet_log(lead["work_area"]))
    notify_alert(ctx, key, lead["name"], reason, where, recovered=recovered)


def notify_alert(ctx: Context, key: str, name: str, reason: str, where: str, *, recovered: bool = False) -> None:
    """Send the one notification for a card or alert file; best effort, after the card is written."""
    if ctx.notifier is None:
        return
    title, body = notify.message(ctx.fleet, name, reason, where, key, recovered=recovered)
    ctx.notifier.notify(key, title, body, ctx.now)


def ensure_fleet_log(ctx: Context, lead: dict) -> list[Entry]:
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
    hang = any(reason.split(":", 1)[0] in (*HANG_REASONS, noidle.VIOLATION) for reason in found.reasons)
    if not hang and len(record["wakes"]) >= prompting["max_prompts_per_hour"]:
        return "rate-limit"
    return ""


@dataclass
class Wake:
    """One wake about to be delivered."""

    found: Found
    body: WakeBody
    running: int
    retry_id: str = ""


def ping_path(path: Path, work_area: str | None) -> str:
    """Return the wake file path relative to the lead's work area when it lies inside, else absolute."""
    if work_area is None or not path.is_relative_to(Path(work_area).resolve()):
        return str(path)
    return str(path.relative_to(Path(work_area).resolve()))


def deliver(ctx: Context, lead: dict, record: dict, seat: Seat, wake: Wake) -> Entry:
    """Write the wake file, sweep stale wakes, send the fixed one-line ping, and classify the result.

    A lead found only by fallback has no herdr name to send to, so the ping goes to its pane ID. A pending wake
    left by an ambiguous send with the same reason set is resent under its id (spec: Wake Identity).
    """
    inbox = Path(lead["inbox"])
    prompting = ctx.policy["prompting"]
    pending = pending_wake(ctx, lead, record, wake.found.reasons)
    wake_id = pending["id"] if pending else stamp(ctx.now)
    tidy_inbox(inbox, ctx.now, prompting["wake_file_ttl_seconds"], prompting["wake_file_retention_days"], True)
    target = lead["name"] if seat.name == lead["name"] else seat.pane
    ctx.gate.sweep(target)
    path = write_wake(inbox, wake_id, render(replace(wake.body, wake_id=wake_id), ctx.policy.get("prompt") or {}))
    line = sender.wake_ping(ping_path(path, lead.get("work_area")), list(wake.found.reasons))
    result = ctx.gate.prompt(target, line, ctx.kinds.get(seat.kind) or {})
    entry = Entry(time=ctx.time, decision="wake", lead=lead["name"], reasons=wake.found.reasons,
                  send={"exit": result.code, "kept": result.kept, "tier": result.tier},
                  wake_file=str(path), warnings=wake.body.warnings, alarm=wake.body.alarm, focused=seat.focused)
    if result.outcome == sender.DELIVERED:
        _record_delivery(record, wake, ctx.now)
        _drop_pending(ctx, lead, record)
        wake.retry_id = wake_id if pending else ""
        if lead["name"] in ctx.lead_missing:
            ctx.lead_missing[lead["name"]]["found"] = True
        return entry
    if result.outcome == sender.AMBIGUOUS:
        _keep_pending(ctx, lead, record, wake_id, wake.found.reasons)
    else:
        path.unlink(missing_ok=True)
    if result.kept:
        ctx.gate.drop(result.message_id)
    if result.outcome == sender.FATAL:
        raise ConfigFatal(f"herdr_send.py exited {result.code} for lead {lead['name']}: {result.detail}")
    if result.outcome == sender.LEAD_MISSING:
        _back_off(record, ctx, SEND_BACKOFF)
        note_missing(ctx, lead, [f"send-lead-missing: {one_line(result.detail)}"], send=True)
    entry.decision, entry.alarm = "skip", ""
    entry.wake_file = str(path) if result.outcome == sender.AMBIGUOUS else ""
    entry.skip_reason = f"send-{result.outcome}: exit {result.code}: {result.detail}"
    return entry


def pending_wake(ctx: Context, lead: dict, record: dict, reasons: list[str]) -> dict | None:
    """Return the lead's pending wake when its reason set matches; a different reason set supersedes it."""
    pending = ctx.pending_wakes.get(lead["name"])
    if pending and record.get("pending_reasons") == list(reasons):
        return pending
    _drop_pending(ctx, lead, record)
    return None


def _keep_pending(ctx: Context, lead: dict, record: dict, wake_id: str, reasons: list[str]) -> None:
    """Keep pending_wake.<lead> after an ambiguous send: the id, the ambiguous flag, and the first attempt's time."""
    first = (ctx.pending_wakes.get(lead["name"]) or {}).get("first_attempt", ctx.time)
    ctx.pending_wakes[lead["name"]] = {"id": wake_id, "ambiguous": True, "first_attempt": first}
    record["pending_reasons"] = list(reasons)


def _drop_pending(ctx: Context, lead: dict, record: dict) -> None:
    ctx.pending_wakes.pop(lead["name"], None)
    record.pop("pending_reasons", None)


def _record_delivery(record: dict, wake: Wake, now: float) -> None:
    _clear_backoff(record, SEND_BACKOFF)
    record["last_wake"] = now
    record["wakes"] = [*(record.get("wakes") or []), now]
    stamp_cadence(record.setdefault("clock", {}), wake.found, now)
    record["pending_running"] = wake.running if "work-pending" in wake.found.reasons else None


# A lookup miss and a delivery miss back off apart: finding the lead clears only the lookup backoff.
LOOKUP_BACKOFF = ("missing_delay", "missing_until")
SEND_BACKOFF = ("send_missing_delay", "send_missing_until")


def _back_off(record: dict, ctx: Context, keys: tuple[str, str]) -> None:
    """Back off from an unreachable lead: start at tick_seconds and double up to an hour or the outcome window."""
    delay = min(max(float(record.get(keys[0], 0)) * 2, ctx.policy["tick_seconds"]), HOUR, noidle.window(ctx.policy))
    record.update({keys[0]: delay, keys[1]: ctx.now + delay})


def _backing_off(record: dict, ctx: Context, keys: tuple[str, str]) -> bool:
    return ctx.now < float(record.get(keys[1], 0))


def _clear_backoff(record: dict, keys: tuple[str, str]) -> None:
    for key in keys:
        record.pop(key, None)


def under_dispatch(record: dict, found: Found, running: int) -> str:
    """Return under-dispatch when this and the previous wake both fire work-pending with no more workers running."""
    previous = record.get("pending_running")
    if "work-pending" in found.reasons and previous is not None and running <= previous:
        return "under-dispatch"
    return ""


def missing_reason(ctx: Context, lead: dict) -> str:
    """Return the lead-missing skip reason, naming the cause and the remedy."""
    name = lead["name"]
    workspace = lead.get("workspace_label") or lead["workspace_id"]
    remedy = (f"run herdr agent rename <pane> {name} on the lead's pane" if ctx.rename_ok
              else f"restart the lead's agent under the name {name}")
    return f"lead-missing: herdr agent name {name} not found in workspace {workspace}; {remedy}, or update leads[].name"


def note_missing(ctx: Context, lead: dict, warnings: list[str], send: bool = False) -> None:
    """Start or continue the lead's missing episode in memory, keeping this miss's warnings.

    A send miss marks the episode so that only a delivered wake, not a lookup, ends it.
    """
    episode = ctx.lead_missing.setdefault(lead["name"], {"since": ctx.now})
    episode.update(found=False, warnings=warnings, send=send)


def tab_warnings(ctx: Context) -> list[str]:
    """Return the degraded warning for a tab list that this tick could not read, else nothing."""
    return [f"degraded: herdr tab list unreadable: {ctx.tabs.error}"] if ctx.tabs and ctx.tabs.error else []


def run_lead(ctx: Context, lead: dict, record: dict) -> list[Entry]:
    """Run one lead's tick and return its log entries; the lookup runs every tick, backoff spaces only wakes."""
    lookup = find_lead(ctx, lead)
    seat = lookup.seat
    noidle.note_pane(ctx, lead["name"], seat is not None and seat.state not in noidle.HUNG_STATES)
    if seat is None:
        warnings = lookup.warnings + tab_warnings(ctx)
        note_missing(ctx, lead, warnings)
        if _backing_off(record, ctx, LOOKUP_BACKOFF):
            return [Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason="lead-missing (backoff)",
                          warnings=warnings)]
        _back_off(record, ctx, LOOKUP_BACKOFF)
        return [Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason=missing_reason(ctx, lead),
                      warnings=warnings)]
    if lookup.anchor is not None:
        ctx.anchors[lead["name"]] = lookup.anchor
    _clear_backoff(record, LOOKUP_BACKOFF)
    if _backing_off(record, ctx, SEND_BACKOFF):
        return [Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason="send-lead-missing (backoff)")]
    if not (ctx.lead_missing.get(lead["name"]) or {}).get("send", True):
        ctx.lead_missing[lead["name"]]["found"] = True
    warnings = lookup.warnings + watch_misses(ctx, lead, record)
    warnings += tab_warnings(ctx)
    try:
        return _assess_and_wake(ctx, lead, record, seat, warnings)
    except ConfigFatal:
        raise
    except FleetError as error:
        if isinstance(error, HerdrUnavailable):
            noidle.note_pane(ctx, lead["name"], False)
        return [Entry(time=ctx.time, decision="error", lead=lead["name"], skip_reason=str(error), warnings=warnings)]


def _assess_and_wake(ctx: Context, lead: dict, record: dict, seat: Seat, warnings: list[str]) -> list[Entry]:
    """Read the lead's world, check the preconditions, and deliver a wake; a read failure raises FleetError."""
    tasks, entries = read_board(ctx, lead, record, warnings)
    if tasks is None:
        return entries
    snap = snapshot(ctx, lead, record, seat, warnings, tasks=tasks)
    warnings += pool_warning(ctx, snap.tasks) + board.malformed_tag_warnings(snap.tasks) + ctx.degraded_warnings
    clock = record.setdefault("clock", {})
    hang_open = hang_window_open(clock, ctx.now, ctx.policy["hang_watch"]["min_minutes_between_wakes"])
    if not hang_open and (snap.stalled or snap.blocked_agents):
        warnings.append("hang-batched: stall and blocked reasons wait for hang_watch.min_minutes_between_wakes")
    found = evaluate(snap, ctx.policy, clock, hang_open)
    check = ctx.outcome_checks.get(lead["name"]) or {}
    if check.get("violation"):
        violation = noidle.violation_found(check["reason"])
        found.reasons += violation.reasons
        found.evidence += violation.evidence
    box = input_box(ctx, seat)
    entries += stuck_input(ctx, lead, record, box)
    skip = precondition_skip(ctx, seat, box, found, record=record, warnings=warnings)
    if skip:
        return [*entries, Entry(time=ctx.time, decision="skip", lead=lead["name"], reasons=found.reasons,
                                skip_reason=skip, warnings=warnings, focused=seat.focused)]
    alarm = under_dispatch(record, found, snap.workers_running)
    section = backend_section(ctx, found, warnings)
    body = WakeBody(reasons=found.reasons, evidence=found.evidence, board_blocked=found.board_blocked,
                    duties=found.duties, running_review=found.running_review, warnings=warnings, alarm=alarm,
                    backends=section)
    wake = Wake(found, body, snap.workers_running)
    entry = deliver(ctx, lead, record, seat, wake)
    if entry.decision == "wake":
        entries += noidle.record_lead_wake(ctx, lead["name"], found.reasons, entry.wake_file, snap.tasks,
                                           retry_id=wake.retry_id)
    return [*entries, entry]


# Spec: Board and State Writes (R-FLEET-066): the unparsable-board episode.
BOARD_DEGRADED = "degraded: board unparsable, using last good copy"
BOARD_SKIP = "board-unparsable"
BOARD_RECOVERED = "The board parses again."


def board_card_key(lead: dict) -> str:
    """Return the key of the lead's unparsable-board operator card."""
    return f"board-unparsable:{lead['name']}"


def read_board(ctx: Context, lead: dict, record: dict,
               warnings: list[str]) -> tuple[list[dict] | None, list[Entry]]:
    """Return the lead's tasks, from the last good copy while the board does not parse, and this tick's entries.

    Tasks are None when neither the board nor its good copy parses; the tick is then a board-unparsable skip.
    A missing board is still a FleetError for the caller.
    """
    path = ctx.board
    try:
        tasks, why = board.load_board_or_good(path)
    except board.BoardUnparsable as error:
        entries = _open_board_card(ctx, lead, record, str(error))
        return None, [*entries, Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason=BOARD_SKIP,
                                      warnings=warnings)]
    if why:
        warnings.append(BOARD_DEGRADED)
        return tasks, _open_board_card(ctx, lead, record, why)
    return tasks, _close_board_card(ctx, lead, record)


def _open_board_card(ctx: Context, lead: dict, record: dict, detail: str) -> list[Entry]:
    """Open the one card of the episode; a failed open leaves no mark, so the next tick tries again."""
    if record.get("board_card"):
        return []
    entries = ensure_fleet_log(ctx, lead)
    code, _, err = ctx.decisions.open_board_card(lead["work_area"], board_card_key(lead), lead["name"], detail)
    if not code:
        record["board_card"] = True
        notify_card(ctx, board_card_key(lead), lead, f"the board does not parse: {detail}")
    return [*entries, _board_entry(ctx, lead, "board-unparsable-card", code, err)]


def _close_board_card(ctx: Context, lead: dict, record: dict) -> list[Entry]:
    """End the episode: close the card and send the recovery note; a failed close retries next tick."""
    if not record.get("board_card"):
        return []
    code, _, err = ctx.decisions.close_card(lead["work_area"], board_card_key(lead), BOARD_RECOVERED)
    if not code:
        del record["board_card"]
        notify_card(ctx, board_card_key(lead), lead, "the board parses again", recovered=True)
    return [_board_entry(ctx, lead, "board-unparsable-cleared", code, err)]


def _board_entry(ctx: Context, lead: dict, reason: str, code: int, err: str) -> Entry:
    if not code:
        return Entry(time=ctx.time, decision="skip", lead=lead["name"], skip_reason=reason)
    return Entry(time=ctx.time, decision="error", lead=lead["name"],
                 skip_reason=f"decision-log exited {code}: {err.strip()}")
