"""The five-minute tick and dry run (Fleet Budget: The Watch, Unreadable and Stale Pools, Dry Run)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import (budget, budget_context, budget_records, budget_watch_delivery, budget_watch_recipients,
               budget_watch_rules, budget_watch_state, budget_window, cli_tolerance, eventlog, file_repair,
               meter, paths, sender)
from .errors import FleetError
from .herdr import Herdr
from .lockfile import single_instance
from .yamlio import dump_yaml


# Alerts sent once for each window, kept by the retained window markers.
PER_WINDOW = frozenset(("AMOUNT", "AMOUNT-WARN", "AMOUNT-STOP", "WINDOW-DRIFT", "RESET-USABLE", "SPILL"))


class Busy(FleetError):
    """Another watch holds the lifetime lock; this run succeeds without taking a tick."""


def run(args: object, io: object, context: budget_context.Context) -> int:
    """Take the shared nonwaiting lock for a live or preview tick."""
    directory = budget_records.state_directory(io.env, io.home)
    cli_tolerance.arguments_checked()
    try:
        with single_instance(directory / "budget-watch", Busy):
            return _tick(args.dry_run, io, context, directory)
    except Busy:
        io.err.write("Note: budget watch lock is held; no tick taken\n")
        return 0


def _records(path: Path, notes: TextIO, dry_run: bool) -> list[dict]:
    if path.exists():
        file_repair.load_repaired(path, budget_records.REPAIR, "fleet-budget watch", notes, dry_run=dry_run)
    return budget_records.Store(path, notes).load()


def _tick(dry_run: bool, io: object, context: budget_context.Context, directory: Path) -> int:
    now = io.now().replace(microsecond=0)
    calendar = budget_watch_rules.calendar(now, context.policy)
    day = now.astimezone(calendar.timezone).date().isoformat()
    path = directory / "budget-watch.yaml"
    state = budget_watch_state.load(path, io.err, dry_run)
    budget_watch_state.prune(state, day)
    records = _records(directory / "budget-records.yaml", io.err, dry_run)
    audience = budget_watch_recipients.read(context.policy, io.env, io.home, Herdr(io.herdr_run))
    for note in audience.notes:
        if note not in state.get("notes", []):  # a note is printed when it first appears, not on every tick
            io.err.write(f"Warning: {note}\n")
    if audience.notes:
        state["notes"] = list(audience.notes)
    else:
        state.pop("notes", None)
    root = paths.agents_root(io.env, io.home)
    gate = sender.Gate(paths.resolve_tool(root, *paths.HERDR_SEND), sender.proc_runner, context.fleet)
    role = context.policy.get("quartermaster") or context.policy.get("admiral") or {}

    def log(text: str) -> None:
        eventlog.append(context.log, text, now.timestamp(), eventlog.limits(context.policy))

    delivery = budget_watch_delivery.Delivery(audience, gate, role, now, env=io.env, log=log)
    output = {"generated_at": meter.fmt(now), "pools": [], "alerts": []}
    code = 0
    for pool in budget.pools(context.policy):
        pool_state = state["pools"].setdefault(pool["name"], {"book": {}})
        try:
            row, candidates = _pool_or_restore(state["pools"], pool, context, records, calendar,
                                               audience=audience, now=now, log=log, dry_run=dry_run)
            pool_state = state["pools"][pool["name"]]
            output["pools"].append(row)
            if row["status"] != "ok" and code != 1:
                code = 3
            _handle(candidates, pool_state, delivery, context.policy, output, day=day, dry_run=dry_run)
        except (FleetError, OSError, ValueError) as error:
            io.err.write(f"Error: budget watch pool {pool['name']}: {error}\n")
            failed = {"pool": pool["name"], "status": "unknown", "reason": str(error)}
            if output["pools"] and output["pools"][-1]["pool"] == pool["name"]:
                output["pools"][-1].update(failed)
            else:
                output["pools"].append(failed)
            code = 1
        if not dry_run:
            budget_watch_state.save(path, state)
    if not dry_run and not budget.pools(context.policy):
        budget_watch_state.save(path, state)
    io.out.write(dump_yaml(output))
    return code


def _pool_or_restore(states: dict, pool: dict, context: budget_context.Context, records: list[dict],
                     calendar: object, *, audience: budget_watch_recipients.Audience, now: datetime,
                     log: Callable[[str], None], dry_run: bool) -> tuple[dict, list[dict]]:
    """Run the pool's rules; when one fails before its alerts are queued, put its state back (R-FLEET-216)."""
    before = copy.deepcopy(states[pool["name"]])
    try:
        return _pool(pool, context, records, calendar, audience, now=now, state=states[pool["name"]],
                     log=log, dry_run=dry_run)
    except (FleetError, OSError, ValueError):
        states[pool["name"]] = before
        raise


def _handle(candidates: list[dict], state: dict, delivery: budget_watch_delivery.Delivery, policy: dict,
            output: dict, *, day: str, dry_run: bool) -> None:
    book = state.setdefault("book", {})
    restop = policy["budget"].get("restop_points", 0.5)
    handled = set()
    for candidate in candidates:
        persistent = candidate["kind"] in PER_WINDOW
        drift = candidate["kind"] == "WINDOW-DRIFT"
        marker = f"{candidate['kind']}|{candidate['window']}|{candidate['scope']}|{candidate['line']}"
        # Reuse the retained window markers; keep their serialized name for existing watch state.
        markers = state.setdefault("amount_markers", {})
        prior = budget_watch_delivery.match(book, candidate, restop)
        marker_window = state["last_sample"]["window"] if drift else candidate["window"]
        if persistent and marker in markers and (prior is None or drift and book[prior]["day"] != day):
            if dry_run:
                preview = budget_watch_delivery.preview(candidate, book, restop)
                output["alerts"].append({**preview, "already_sent": True})
            else:
                markers[marker] = {"day": day, "window": marker_window}
            continue
        if dry_run:
            output["alerts"].append(budget_watch_delivery.preview(candidate, book, restop))
            if prior:
                handled.add(prior)
        else:
            key, entry = budget_watch_delivery.install(book, candidate, restop)
            try:
                delivery.send(key, entry)
            finally:
                if persistent and entry["logged"]:
                    markers[marker] = {"day": day, "window": marker_window}
            handled.add(key)
            output["alerts"].append({"kind": entry["kind"], "pool": entry["pool"],
                                     "recipients": entry["recipients"], "outcomes": dict(entry["outcomes"])})
    for key, entry in book.items():
        if entry["day"] != day or entry["complete"] or key in handled:
            continue
        if dry_run:
            output["alerts"].append(budget_watch_delivery.preview(entry, book, restop))
        else:
            delivery.send(key, entry)


def _last_readable(history: list[meter.Reading], sample: dict | None) -> meter.Reading | None:
    """Keep the last sample's age and the meter's value kind for balance-to-spend conversion."""
    last = max((item for item in history if item.ok), key=lambda item: item.read_at, default=None)
    if sample and (last is None or meter.parse_stamp(sample["read_at"]) > last.read_at):
        stamp = meter.parse_stamp(sample["read_at"])
        return replace(last, read_at=stamp, used=sample["used"]) if last else meter.Reading(stamp, sample["used"])
    return last


def _pool(pool: dict, context: budget_context.Context, records: list[dict], calendar: object,
          audience: budget_watch_recipients.Audience, *, now: datetime, state: dict,
          log: Callable[[str], None], dry_run: bool) -> tuple[dict, list[dict]]:
    name = pool["name"]
    entries = budget_context.entries(context.log)
    history = [reading for text in meter.meter_lines(entries, name)
               if (reading := meter.parse_meter_text(text)) is not None]
    command, timeout, max_age = budget.meter_settings(pool)
    current = meter.read(command, timeout, now)
    if meter.should_record(entries, name, current, False, calendar.timezone, expected_hours=pool.get("window_hours")):
        log(meter.meter_text(name, current, dry_run=dry_run))
        history.append(current)
    readable = [item for item in history if item.ok]
    last = _last_readable(readable, state.get("last_sample"))
    age = (now - last.read_at).total_seconds() if last else None
    status = "unknown" if not current.ok else "stale" if age is not None and age > max_age else "ok"
    row = {"pool": name, "status": status, "used": meter.spent(readable, last) if last else None, "age_seconds": age,
           "reason": current.error if not current.ok else "stale meter reading" if status == "stale" else ""}
    day = now.astimezone(calendar.timezone).date().isoformat()
    if status != "ok":
        if not _goes_down(state, context.policy["budget"].get("meter_down_reads", 3)):
            return row, []
        # One METER-DOWN per outage, keyed by the tick that reports it.
        return row, [_outage(name, "METER-DOWN", row["reason"], audience.holder, day, window=meter.fmt(now))]
    window = budget_window.resolve(history, current, pool.get("window_hours"))
    tick = budget_watch_rules.Tick(pool, context.policy, records, current, [*history, current], calendar,
                                   audience, day, state.get("last_sample"), window)
    candidates = []
    if _comes_up(state):
        candidates.append(_outage(name, "METER-UP", "", audience.holder, day, window=meter.fmt(now)))
    candidates.extend(budget_watch_rules.window_alerts(tick))
    candidates.extend(budget_watch_rules.free_resets(tick))
    candidates.extend(budget_watch_rules.amounts(tick) if pool.get("unit", "percent") == "amount"
                      else budget_watch_rules.percent(tick))
    if not dry_run:
        for line in budget_watch_rules.shortfall(tick):
            log(line)
    state["last_sample"] = {**budget_watch_delivery.sample(current, tick.window_key),
                            **budget_watch_rules.in_force(tick)}
    if current.value_kind == "balance_amount":
        state["last_sample"]["spent"] = meter.spent([*history, current], current)
    return row, candidates


def _goes_down(state: dict, threshold: int) -> bool:
    """Count a failed read; return True once per outage, when the count reaches the threshold (R-FLEET-205)."""
    if "failures" not in state:
        # State from before failure counts has no METER-DOWN it can pair with.
        state["down"] = False
    state["failures"] = state.get("failures", 0) + 1
    if state.get("down") or state["failures"] < threshold:
        return False
    state["down"] = True
    return True


def _comes_up(state: dict) -> bool:
    """Clear the outage on a good read; return True only after a sent METER-DOWN (R-FLEET-205)."""
    # State from before failure counts has no METER-DOWN to pair with.
    sent = bool(state.get("down")) and "failures" in state
    state["down"] = False
    state["failures"] = 0
    return sent


def _outage(pool: str, kind: str, reason: str, holder: str, day: str, *, window: str = "") -> dict:
    return {"day": day, "kind": kind, "pool": pool, "window": window, "scope": "", "line": None,
            "values": {"reason": reason}, "text": f"{kind} {pool} {reason} prompted={holder} relays={holder}",
            "recipients": [holder], "outcomes": {}, "complete": False, "logged": False, "inbox": False}
