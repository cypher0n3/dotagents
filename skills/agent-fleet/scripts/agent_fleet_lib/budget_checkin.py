"""Budget reports from retained readings (Fleet Budget: Check-In, Window Objects, and Cost Hints)."""

from __future__ import annotations

import math
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import TextIO

from . import budget, budget_lines, budget_records, budget_window, meter, noidle_log
from . import budget_watch_delivery, budget_watch_rules, budget_watch_state

ALERTS = frozenset(("STOP", "BREACH", "FLOOR", "JUMP", "AMOUNT", "AMOUNT-WARN", "AMOUNT-STOP", "EARLY-RESET",
                    "WINDOW-DRIFT", "METER-DOWN", "METER-UP", "CARRIED", "DELIVERY",
                    "RESET-USABLE", "RESET-EXPIRING", "SPILL"))


def _events(entries: list[str]) -> list[str]:
    unique = dict.fromkeys(noidle_log.strip_carried(entry) for entry in entries)
    return sorted(unique, key=lambda entry: entry.split(" ", 1)[0])


def readings(entries: list[str], pool: str, now: datetime) -> list[meter.Reading]:
    """Parse the shared METER history, preserving append order and unreadable readings."""
    return [meter.parse_meter_text(text) or meter.Reading(now, error="malformed METER line")
            for text in meter.meter_lines(_events(entries), pool)]


def window_object(window: budget_window.Window) -> dict:
    """Serialize the shared window without copying its historical Reading objects."""
    return {"state": window.state, "start": meter.fmt(window.start), "resets_at": meter.fmt(window.resets_at),
            "length_hours": window.length_hours, "expected_hours": window.expected_hours,
            "read_at": meter.fmt(window.read_at), "drift": window.drift, "early_reset": window.early_reset}


def _status(history: list[meter.Reading], now: datetime, max_age: int,
            sample: dict | None) -> tuple[dict, meter.Reading | None]:
    good = [row for row in history if row.ok]
    last = good[-1] if good else None
    if sample and (last is None or meter.parse_stamp(sample["read_at"]) > last.read_at):
        stamp = meter.parse_stamp(sample["read_at"])
        if last:
            last = replace(last, used=sample["used"], read_at=stamp)
        else:
            start, reset = sample["window"].split("|")
            last = meter.Reading(stamp, sample["used"], meter.parse_stamp(start), meter.parse_stamp(reset))
        good.append(last)
    age = (now - last.read_at).total_seconds() if last else None
    status, reason = "ok", ""
    if last is None or (history and not history[-1].ok and history[-1].read_at >= last.read_at):
        status, reason = "unknown", history[-1].error if history else "no readable METER line"
    elif age > max_age:
        status, reason = "stale", "last readable meter sample is stale"
    return {"status": status, "used": meter.spent(good, last) if last else None,
            "age_seconds": age, "reason": reason, "flags": [] if status == "ok" else [status]}, last


def _percent(pool: dict, rows: list[dict], history: list[meter.Reading], current: meter.Reading,
             window: budget_window.Window, *, policy: dict, now: datetime, fleet: str) -> dict:
    name = pool["name"]
    local = budget_watch_rules.calendar(now, policy)
    target, due = budget_records.effective_target(rows, name, now, fleet=fleet)
    unit = pool.get("unit", "percent")
    scale = 1.0 if unit == "percent" else target / 100
    rules = budget_lines.Rules(target, budget_records.due_value(due), budget_records.day_target(
        rows, name, now.astimezone(local.timezone).date().isoformat(), now, fleet=fleet),
        budget_records.effective_cap(rows, name, now, fleet=fleet))
    today = [row for row in history if row.ok and row.read_at.astimezone(local.timezone).date()
             == now.astimezone(local.timezone).date() and row.read_at >= window.start]
    line = budget_lines.day_line(window, today[0] if today else current, rules, now, local)
    limit = 100 if unit == "percent" else rules.cap if rules.cap is not None else target
    projection = budget_lines.projection(history, current, window, line, pool["meter"].get("step", 1), limit=limit)
    difference = current.used - line.mark
    flags = []
    if difference > policy["budget"]["over_pace_percent"] * scale:
        flags.append("over_pace")
    ceiling = budget_records.selected(rows, name, "ceiling", now, fleet=fleet)
    if difference < -policy["budget"]["behind_pace_percent"] * scale and ceiling is None:
        flags.append("behind_pace")
    resolved_due = window.start + rules.due if isinstance(rules.due, timedelta) else rules.due
    return {"target": target, "cap": rules.cap, "due": meter.fmt(resolved_due) if resolved_due else None,
            "day_target": line.day_target, "mark": line.mark,
            "window_mark": budget_lines.window_mark(now, window.start, window.resets_at, target),
            "pace": "on the mark" if abs(difference) <= 1 else "over" if difference > 0 else "behind",
            "late_start": line.late_start, "flags": flags, **_projection(projection)}


def _paced(pool: dict, records: list[dict], now: datetime, fleet: str) -> bool:
    """A percent pool always has a line; an amount pool only with a target or ceiling (Fleet Budget, Amount Pools)."""
    if pool.get("unit", "percent") == "percent":
        return True
    return any(budget_records.selected(records, pool["name"], kind, now, fleet=fleet) for kind in ("target", "ceiling"))


def _spent(history: list[meter.Reading]) -> list[meter.Reading]:
    """Express every readable reading as the amount spent, so the shared line arithmetic applies."""
    return [replace(row, used=meter.spent(history, row), value_kind="used_amount") if row.ok else row
            for row in history]


def _projection(projection: budget_lines.Projection) -> dict:
    return {"projection": projection.status, "baseline_hours": projection.baseline_hours,
            "rate_per_hour": asdict(projection.rate_per_hour) if projection.rate_per_hour else None,
            "projected": asdict(projection.projected) if projection.projected else None,
            "window_projected": asdict(projection.window_projected) if projection.window_projected else None,
            "day_projection": projection.day_flag, "window_projection": projection.window_flag,
            "exhausts_at": meter.fmt(projection.exhausts_at) if projection.exhausts_at else None}


def pool_result(pool: dict, records: list[dict], entries: list[str], policy: dict,
                now: datetime, *, fleet: str, watch: dict | None = None) -> dict:
    """Keep every pool visible; unavailable values are null and never interpreted as zero."""
    history = readings(entries, pool["name"], now)
    sample = (watch or {}).get("pools", {}).get(pool["name"], {}).get("last_sample")
    result, current = _status(history, now, budget.meter_settings(pool)[2], sample)
    result = {"pool": pool["name"], **result, "last_window": last_window(entries, pool["name"])}
    if pool.get("shared"):
        result.update(shared=True, note="usage includes use outside the fleet")
    unit = pool.get("unit", "percent")
    if unit == "percent" and result["status"] != "ok":
        target, due = budget_records.effective_target(records, pool["name"], now, fleet=fleet)
        result.update(target=target, due=due,
                      cap=budget_records.effective_cap(records, pool["name"], now, fleet=fleet),
                      day_target=None, mark=None, pace=None, projection="unknown", baseline_hours=None,
                      rate_per_hour=None, projected=None, window_projected=None, exhausts_at=None)
    if unit == "amount":
        target, _ = budget_records.effective_target(records, pool["name"], now, fleet=fleet, unit=unit)
        cap = budget_records.effective_cap(records, pool["name"], now, fleet=fleet)
        amount = cap if cap is not None else target
        shares = policy["budget"].get("amount_alert_percents", [50, 90])
        result.update(unit=unit, budget=amount, thresholds=[{"percent": share, "amount": amount * share / 100}
                      for share in shares] if amount is not None else [])
    if current:
        result.update(_free_resets(current))
        window = budget_window.resolve(history, current, pool.get("window_hours"))
        result["window"] = window_object(window)
        if result["status"] == "ok" and _paced(pool, records, now, fleet):
            spent = _spent(history) if unit == "amount" else history
            used = replace(current, used=result["used"], value_kind="used_amount") if unit == "amount" else current
            result.update(_percent(pool, records, spent, used, window, policy=policy, now=now, fleet=fleet))
        if window.drift != "none":
            result["flags"].append("reset_mismatch")
        if window.early_reset:
            result["flags"].append("early_reset")
    else:
        result["window"] = None
    if result["flags"]:
        result["flag"] = result["flags"][0]
    return result


def _free_resets(current: meter.Reading) -> dict:
    """Show the free reset values of the last readable reading (Fleet Budget, Check-In)."""
    values = (current.resets_available, current.resets_applicable, current.resets_expire_at)
    if values == (None, None, None):
        return {}
    return {"free_resets": {"available": values[0], "applicable": values[1],
                            "expires_at": meter.fmt(values[2]) if values[2] else None}}


def last_window(entries: list[str], pool: str) -> dict | None:
    """Return the pool's newest WINDOW-END line (Fleet Budget, Shortfall Lines), or None."""
    for entry in reversed(_events(entries)):
        stamp, _, text = entry.partition(" ")
        words = text.split()
        if words[:2] == ["WINDOW-END", pool]:
            fields = dict(word.split("=", 1) for word in words[2:] if "=" in word)
            try:
                return {"at": stamp, **{key: float(fields[key]) for key in ("used", "target", "short")}}
            except (KeyError, ValueError):
                continue
    return None


def alerts_today(entries: list[str], now: datetime) -> list[dict]:
    """Retain complete alert text, including prompted recipients and DELIVERY outcomes, from the log."""
    result = []
    zone = budget_watch_rules.local_zone(now)
    for entry in _events(entries):
        stamp, _, text = entry.partition(" ")
        words = text.split()
        if len(words) < 2 or words[0] not in ALERTS:
            continue
        if meter.parse_stamp(stamp).astimezone(zone).date() == now.astimezone(zone).date():
            result.append({"at": stamp, "kind": words[0], "pool": words[1],
                           "text": text, **_alert_details(words)})
    return result


def _alert_details(words: list[str]) -> dict:
    if words[0] == "DELIVERY" and len(words) >= 5:
        return {"alert": words[2], "recipients": [words[3]], "outcomes": {words[3]: " ".join(words[4:])}}
    fields = dict(word.split("=", 1) for word in words[2:] if "=" in word)
    names = fields.get("prompted", "nobody")
    return {"recipients": names.split(",") if names != "nobody" else [], "outcomes": {},
            "relays": fields.get("relays")}


def check_in(policy: dict, records: list[dict], entries: list[str], now: datetime, *, fleet: str,
             watch: dict | None = None) -> dict:
    """Build one YAML-ready result using the records and shared arithmetic as the source of rules."""
    pools = [pool_result(pool, records, entries, policy, now, fleet=fleet, watch=watch)
             for pool in budget.pools(policy)]
    for pool, declaration in zip(pools, budget.pools(policy)):
        if (pool["status"] == "ok" and "day_target" in pool and pool["used"] >= pool["day_target"]
                and not declaration.get("coordination_only") and declaration.get("unit", "percent") == "percent"
                and not _stopped(pool, watch, policy, now, fleet=fleet, records=records)):
            pool["flags"].append("stop_pending")
            pool.setdefault("flag", "stop_pending")
    return {"generated_at": meter.fmt(now),
            "records": [{**row, "until": row.get("until")} for row in budget_records.active(records, now)],
            "pools": pools,
            "alerts_today": alerts_today(entries, now)}


def load_watch(path: Path, notes: TextIO) -> dict:
    """Read and repair through the watch's own schema; never copy or reinterpret its store."""
    if not path.exists():
        return {"pools": {}}
    return budget_watch_state.load(path, notes, dry_run=False)


def _stopped(pool: dict, watch: dict | None, policy: dict, now: datetime, *, fleet: str, records: list[dict]) -> bool:
    book = (watch or {}).get("pools", {}).get(pool["pool"], {}).get("book", {})
    if not book:
        return False
    match = budget_watch_delivery.match
    window = pool["window"]
    day = now.astimezone(budget_watch_rules.local_zone(now)).date().isoformat()
    candidate = {"day": day, "line": pool["day_target"],
                 "window": f"{window['start']}|{window['resets_at']}", "scope": ""}
    scoped = any(row["scope"].get("fleet") == fleet and row["kind"] in ("target", "ceiling", "cap", "day-target")
                 and (row["kind"] != "day-target" or row["day"] == candidate["day"])
                 for row in budget_records.active(records, now, pool=pool["pool"]))
    candidate["scope"] = fleet if scoped else ""
    for kind in ("STOP", "CARRIED"):
        key = match(book, {**candidate, "kind": kind}, policy["budget"].get("restop_points", 0.5))
        if key is not None and book[key]["complete"]:
            return True
    return False


def _burn_samples(pool: str, entries: list[str]) -> dict[tuple[str, str | None], list[float]]:
    samples: dict[tuple[str, str | None], list[float]] = {}
    for entry in _events(entries):
        words = meter.event_text(entry).split()
        if len(words) != 5 or words[:2] != ["BURN", pool]:
            continue
        try:
            value = float(words[4])
        except ValueError:
            continue
        if math.isfinite(value) and value >= 0:
            samples.setdefault((words[2], words[3]), []).append(value)
    return samples


def hints(pool: dict, records: list[dict], entries: list[str], now: datetime) -> list[dict]:
    """Prefer active records to medians of the last ten valid BURN samples, with explicit missing hints."""
    samples = {} if pool.get("shared") else _burn_samples(pool["name"], entries)
    manual = [row for row in budget_records.active(records, now, pool=pool["name"]) if row["kind"] == "cost-hint"]
    cheap = (pool.get("allowance") or {}).get("cheap_models") or []
    keys = list(dict.fromkeys((row["model"], row.get("effort")) for row in cheap))
    keys.extend(key for key in samples if key not in keys)
    keys.extend((row["scope"]["model"][0], row["scope"].get("effort")) for row in manual
                if (row["scope"]["model"][0], row["scope"].get("effort")) not in keys)
    result = []
    for model, effort in dict.fromkeys(keys):
        matches = [row for row in manual if row["scope"]["model"] == [model] and row["scope"].get("effort") == effort]
        learned = samples.get((model, effort), [])[-10:]
        if matches:
            result.extend({"model": model, "effort": effort, "value": row["value"], "source": "record",
                           "scope": row["scope"], "record": row["id"]} for row in matches)
        else:
            result.append({"model": model, "effort": effort, "value": median(learned) if learned else None,
                           "source": "learned" if learned else None})
    return result
