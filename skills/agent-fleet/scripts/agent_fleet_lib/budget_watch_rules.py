"""Pure watch alert decisions (Fleet Budget: The Watch, Stops and Breaches, Floors, Jumps, Amount Pools)."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import budget_lines, budget_records, budget_window, meter
from .budget_watch_recipients import Audience

STOP_TEXT = ("This is an automated budget alert, not the operator. The stop covers workers and routine subagents "
             "only. Captains and coordinators keep coordinating and open no new seat on this pool. The "
             "quartermaster's work is not stopped; the quartermaster relays a request for a grant.")
FINISH_TEXT = ("This is an automated budget alert, not the operator. Budget stop for workers: finish your current "
               "unit (commit, gate, push, report), take nothing new, then close.")
SHARED_TEXT = "This pool is shared with users outside the fleet, so its usage includes use outside the fleet."
QUIET_STOP_TEXT = ("This is an automated budget alert, not the operator. This is a quiet-mode stop: every seat on this "
                   "pool, captains and coordinators included, now does only landings, failures, and operator items, "
                   "and opens no new seat on this pool. The quartermaster relays a request for more.")


@dataclass
class Tick:
    """One pool's readings and applicable rules, with all time and membership supplied by the caller."""

    pool: dict
    policy: dict
    records: list[dict]
    current: meter.Reading
    history: list[meter.Reading]
    calendar: budget_lines.Calendar
    audience: Audience
    day: str
    sample: dict | None
    window: budget_window.Window

    @property
    def window_key(self) -> str:
        """Use the shared resolver's stable window times as the marker identity."""
        return f"{meter.fmt(self.window.start)}|{meter.fmt(self.window.resets_at)}"


def alert(tick: Tick, kind: str, values: dict, recipients: list[str], *, line: float | None = None,
          scope: str = "", window: str | None = None, quiet: bool = False, workers: list[str] | None = None) -> dict:
    """Create the durable message, including the prompted names and relay on its first log line."""
    positional = {"AMOUNT": "percent", "WINDOW-DRIFT": "drift"}.get(kind)
    fields = " ".join(("" if key == positional else f"{key}=") +
                      (meter.number(value) if isinstance(value, (int, float)) else str(value))
                      for key, value in values.items())
    text = (f"{kind} {tick.pool['name']} {fields} prompted={','.join(recipients) or 'nobody'} "
            f"relays={tick.audience.holder or 'unconfigured'}")
    extra = {}
    if kind in ("STOP", "AMOUNT-STOP"):
        shared = f" {SHARED_TEXT}" if tick.pool.get("shared") else ""
        if workers:
            extra = {"workers": list(workers), "worker_text": f"{text}\n{FINISH_TEXT}{shared}"}
        text += f"\n{QUIET_STOP_TEXT if quiet else STOP_TEXT}{shared}"
    if kind == "FLOOR":
        text += "\nThe projected range is what coordination alone reaches."
    return {"day": tick.day, "kind": kind, "pool": tick.pool["name"], "window": window or tick.window_key,
            "scope": scope, "line": line, "values": values, "text": text, "recipients": recipients,
            "outcomes": {}, "complete": kind == "CARRIED", "logged": False, "inbox": False, **extra}


def baseline(tick: Tick) -> meter.Reading:
    """Find today's first readable METER in this window, as the shared line module requires."""
    today = [item for item in tick.history if item.ok
             and item.read_at.astimezone(tick.calendar.timezone).date().isoformat() == tick.day
             and tick.window.start <= item.read_at <= tick.current.read_at]
    return today[0] if today else tick.current


def rules_for(tick: Tick, scope: str) -> budget_lines.Rules:
    """Select scoped records through the record module, retaining due times and today's override."""
    name, now = tick.pool["name"], tick.current.read_at
    target, due = budget_records.effective_target(tick.records, name, now, fleet=scope or None)
    cap = budget_records.effective_cap(tick.records, name, now, fleet=scope or None)
    daily = budget_records.day_target(tick.records, name, tick.day, now, fleet=scope or None)
    return budget_lines.Rules(target, budget_records.due_value(due), daily, cap)


def percent(tick: Tick) -> list[dict]:
    """Compute scoped STOP or FLOOR and BREACH decisions, followed by the sample-based jump."""
    scoped = scoped_fleets(tick)
    result = []
    for scope in ["", *sorted(scoped)]:
        result.extend(_percent_scope(tick, scope, scoped if not scope else set()))
    result.extend(_jump(tick))
    result.extend(_spill(tick))
    return result


def _spill(tick: Tick) -> list[dict]:
    """Tell who now spends money once a model-scoped pool is used up (Fleet Budget, Spills to Paid Use)."""
    target = tick.pool.get("spills_to")
    if not target or tick.current.used < 100:
        return []
    found = alert(tick, "SPILL", {"used": tick.current.used, "spills_to": target}, tick.audience.spill(tick.pool))
    found["text"] += (f"\nFurther use of {', '.join(tick.pool['models'])} now charges the money pool {target}. "
                      "Move seats off those models or ask the quartermaster for a grant on that pool.")
    return [found]


def _percent_scope(tick: Tick, scope: str, excluded: set[str]) -> list[dict]:
    rules = rules_for(tick, scope)
    line = budget_lines.day_line(tick.window, baseline(tick), rules, tick.current.read_at, tick.calendar)
    daily, used = line.day_target, tick.current.used
    values = {"used": used, "day_target": daily, "cap": rules.cap if rules.cap is not None else "none"}
    result = []
    if used >= daily:
        if tick.pool.get("coordination_only"):
            projected = budget_lines.projection(tick.history, tick.current, tick.window, line,
                                                tick.pool["meter"].get("step", 1))
            report = {**values, "target": line.target,
                      "projected": asdict(projected.projected) if projected.projected else "unknown",
                      "window_projected": (asdict(projected.window_projected)
                                           if projected.window_projected else "unknown")}
            result.append(alert(tick, "FLOOR", report, [tick.audience.holder], line=daily, scope=scope))
        elif line.start_value >= daily:
            result.append(alert(tick, "CARRIED", values, [], line=daily, scope=scope))
        else:
            result.append(alert(tick, "STOP", values, tick.audience.stop(tick.pool, scope, excluded),
                                line=daily, scope=scope, quiet=tick.pool.get("stop_scope") == "all",
                                workers=tick.audience.stop_workers(tick.pool, scope, excluded)))
    breach = rules.cap if rules.cap is not None else daily + tick.policy["budget"].get("breach_margin_points", 1)
    can_breach = not tick.pool.get("coordination_only") or rules.cap is not None
    if line.start_value <= breach < used and can_breach:
        result.append(alert(tick, "BREACH", values, [tick.audience.holder],
                            line=rules.cap if rules.cap is not None else daily, scope=scope))
    return result


def _jump(tick: Tick) -> list[dict]:
    sample = tick.sample
    if sample is None:
        previous = [item for item in tick.history if item.ok and not item.dry_run
                    and item.read_at < tick.current.read_at]
        if previous:
            last = previous[-1]
            sample = {"used": last.used, "read_at": meter.fmt(last.read_at),
                      "window": f"{meter.fmt(last.start)}|{meter.fmt(last.resets)}"}
    if sample is None or sample["window"] != tick.window_key:
        return []
    if tick.current.used - sample["used"] <= tick.policy["budget"].get("jump_points", 5):
        return []
    minutes = (tick.current.read_at - meter.parse_stamp(sample["read_at"])).total_seconds() / 60
    return [alert(tick, "JUMP", {"from": sample["used"], "to": tick.current.used, "minutes": minutes},
                  tick.audience.jumps(tick.pool), window=f"{tick.window_key}|{meter.fmt(tick.current.read_at)}")]


def scoped_fleets(tick: Tick) -> set[str]:
    """Find fleets with a distinct active pool rule, excluding another day's overrides."""
    active = budget_records.active(tick.records, tick.current.read_at, pool=tick.pool["name"])
    return {row["scope"]["fleet"] for row in active if row["kind"] in ("target", "ceiling", "cap", "day-target")
            and "fleet" in row["scope"] and (row["kind"] != "day-target" or row["day"] == tick.day)}


def amounts(tick: Tick) -> list[dict]:
    """Alert at configured budget shares, with a hard stop only when a cap exists."""
    scoped = scoped_fleets(tick)
    result = []
    for scope in ["", *sorted(scoped)]:
        result.extend(_amount_scope(tick, scope, scoped if not scope else set()))
    return result


def _amount_scope(tick: Tick, scope: str, excluded: set[str]) -> list[dict]:
    now, name = tick.current.read_at, tick.pool["name"]
    cap_record = budget_records.selected(tick.records, name, "cap", now, fleet=scope or None)
    cap = cap_record["value"] if cap_record else None
    target = budget_records.selected(tick.records, name, "target", now, fleet=scope or None)
    warn = budget_records.selected(tick.records, name, "warn", now, fleet=scope or None)
    budget = cap if cap is not None else target["value"] if target else None
    used = meter.spent(tick.history, tick.current)
    result = []
    if warn and used >= warn["value"]:
        result.append(alert(tick, "AMOUNT-WARN", {"warn": warn["value"], "spent": used}, [tick.audience.holder],
                            line=warn["value"], scope=scope))
    if budget is None:
        return result
    shares = tick.pool.get("amount_alert_percents", tick.policy["budget"].get("amount_alert_percents", [50, 90]))
    result.extend(alert(tick, "AMOUNT", {"percent": share, "spent": used, "budget": budget},
                        [tick.audience.holder], line=share, scope=scope)
                  for share in shares if used >= budget * share / 100)
    if cap is not None and used >= cap:
        quiet = tick.pool.get("stop_scope") == "all" or cap_record.get("stop_scope") == "all"
        result.append(alert(tick, "AMOUNT-STOP", {"spent": used, "cap": cap},
                            tick.audience.stop(tick.pool, scope, excluded), scope=scope, quiet=quiet,
                            workers=tick.audience.stop_workers(tick.pool, scope, excluded)))
    return result


def free_resets(tick: Tick) -> list[dict]:
    """Tell the quartermaster when a free reset is worth applying or is about to expire."""
    current, settings = tick.current, tick.policy["budget"]
    result = []
    if current.resets_applicable and tick.pool.get("unit", "percent") == "percent" and _near_limit(tick):
        values = {"used": current.used, "available": current.resets_available
                  if current.resets_available is not None else "unknown", "resets": meter.fmt(tick.window.resets_at)}
        result.append(alert(tick, "RESET-USABLE", values, [tick.audience.holder]))
    expires = current.resets_expire_at
    if (current.resets_available and expires is not None
            and expires - current.read_at <= timedelta(days=settings.get("reset_expiry_days", 3))):
        values = {"available": current.resets_available, "expires": meter.fmt(expires)}
        result.append(alert(tick, "RESET-EXPIRING", values, [tick.audience.holder]))
    return result


def _near_limit(tick: Tick) -> bool:
    if tick.current.used >= 100 - tick.policy["budget"].get("reset_near_points", 5):
        return True
    line = budget_lines.day_line(tick.window, baseline(tick), rules_for(tick, ""), tick.current.read_at,
                                 tick.calendar)
    projected = budget_lines.projection(tick.history, tick.current, tick.window, line,
                                        tick.pool["meter"].get("step", 1)).window_projected
    return projected is not None and projected.high >= 100


def window_alerts(tick: Tick) -> list[dict]:
    """Report a distinct drift and an early reset, using the prior nonpending reading for usage."""
    result = []
    window = tick.window
    # A reset with nothing used frees nothing (R-FLEET-204).
    if window.early_reset and window.previous and window.previous.used > 0:
        previous = window.previous
        values = {"used_before": previous.used, "at": meter.fmt(tick.current.read_at),
                  "resets": meter.fmt(window.resets_at)}
        result.append(alert(tick, "EARLY-RESET", values, [tick.audience.holder],
                            window=f"{meter.fmt(previous.start)}|{meter.fmt(previous.resets)}"))
    if window.drift != "none":
        values = {"drift": window.drift, "start": meter.fmt(tick.current.start),
                  "resets": meter.fmt(tick.current.resets)}
        result.append(alert(tick, "WINDOW-DRIFT", values, [tick.audience.holder],
                            window=f"{window.drift}|{values['start']}|{values['resets']}"))
    return result


def in_force(tick: Tick) -> dict:
    """Return the target and day target this tick judges the pool by, kept on the sample (Shortfall Lines)."""
    name, now = tick.pool["name"], tick.current.read_at
    unit = tick.pool.get("unit", "percent")
    result = {}
    target, _ = budget_records.effective_target(tick.records, name, now, unit=unit)
    if target is not None:
        result["target"] = target
    if unit == "percent":
        result["day_target"] = budget_lines.day_line(tick.window, baseline(tick), rules_for(tick, ""), now,
                                                     tick.calendar).day_target
    return result


def shortfall(tick: Tick) -> list[str]:
    """Return the WINDOW-END and DAY-END lines that close the previous sample's window and day."""
    sample = tick.sample
    if sample is None:
        return []
    lines = []
    used = meter.number(sample.get("spent", sample["used"]))
    start = sample["window"].split("|")[0]
    begun = meter.parse_stamp(start)
    pending = begun == meter.parse_stamp(sample["read_at"])
    tolerance = meter.tolerance(tick.current, tick.pool.get("window_hours"))
    if "target" in sample and not pending and tick.window.start - begun > tolerance:
        short = max(0.0, sample["target"] - sample.get("spent", sample["used"]))
        lines.append(f"WINDOW-END {tick.pool['name']} used={used} "
                     f"target={meter.number(sample['target'])} short={meter.number(short)}")
    day = meter.parse_stamp(sample["read_at"]).astimezone(tick.calendar.timezone).date().isoformat()
    if "day_target" in sample and day != tick.day:
        lines.append(f"DAY-END {tick.pool['name']} used={used} "
                     f"day_target={meter.number(sample['day_target'])}")
    return lines


def calendar(now: datetime, policy: dict) -> budget_lines.Calendar:
    """Resolve the local calendar at the clock boundary; calculations receive it explicitly."""
    budget = policy.get("budget") or {}
    # astimezone() alone returns a fixed offset; TZ supplies the DST-aware local zone where configured.
    return budget_lines.Calendar(local_zone(now), budget.get("quiet_hours") or {},
                                 frozenset(date.fromisoformat(day) for day in budget.get("quiet_days", [])))


def local_zone(now: datetime) -> tzinfo:
    """Read the local zone at the process boundary, preserving DST transitions in day arithmetic."""
    name = os.environ.get("TZ", "").removeprefix(":")
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    try:
        with Path("/etc/localtime").open("rb") as stream:
            return ZoneInfo.from_file(stream)
    except (OSError, ValueError):
        return now.astimezone().tzinfo or timezone.utc
