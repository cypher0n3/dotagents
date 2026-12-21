"""Budget baseline selection for the shared carry mechanism (Fleet Budget: Event Log Rotation)."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import budget_carry_sources, budget_records, meter, noidle_log
from .paths import user_home

_MARKERS = {"STOP", "BREACH", "FLOOR", "CARRIED", "AMOUNT", "AMOUNT-WARN", "AMOUNT-STOP", "EARLY-RESET"}
_BUDGET = _MARKERS | {"METER", "GRANT-START", "NOTIONAL-START", "BURN", "BUDGET-ADD", "WINDOW-END"}


def indices(lines: list[str], log: Path, now: datetime, notes: TextIO) -> set[int]:
    """Select baselines in log order, consulting only the authoritative store for record activity."""
    texts = [meter.event_text(noidle_log.strip_carried(line)) for line in lines]
    if not any(text.split(" ", 1)[0] in _BUDGET for text in texts):
        return set()
    # Event logs live at <state>/fleet-monitor/<fleet>/event_log.yaml; the store is host-wide.
    store = budget_records.Store(log.parent.parent.parent / "quartermaster" / "budget-records.yaml", notes)
    active = {record["id"] for record in budget_records.active(store.load(missing_ok=False), now)}
    env = os.environ
    home = user_home(env)
    policy = budget_carry_sources.policy_for(log, env, home)
    pools = {words[1] for text in texts if len(words := text.split()) >= 3 and words[0] == "NOTIONAL-START"}
    running = budget_carry_sources.running(policy, pools, env, home) if pools else {}
    return budget_carry_sources.meter_indices(lines, policy, now) | _baselines(lines, now, active, running)


def _baselines(lines: list[str], now: datetime, active: set[str], running: dict[str, set[str]]) -> set[int]:
    latest: dict[tuple[str, ...], int] = {}
    first: dict[str, int] = {}
    chosen: set[int] = set()
    for index, line in enumerate(lines):
        words = meter.event_text(noidle_log.strip_carried(line)).split()
        if len(words) < 2:
            continue
        kind, pool = words[:2]
        local_day = _today(lines[index], now)
        if kind == "WINDOW-END":
            latest[(kind, pool)] = index
        elif kind == "METER":
            latest[(kind, pool)] = index
            if local_day:
                first.setdefault(pool, index)
        elif kind == "GRANT-START" and len(words) >= 3 and words[2] in active:
            latest[(kind, words[2])] = index
        elif kind == "BUDGET-ADD" and pool in active:
            latest[(kind, pool)] = index
        elif kind == "NOTIONAL-START" and len(words) >= 3 and words[2] in running.get(pool, set()):
            latest[(kind, pool, words[2])] = index
        elif kind == "BURN" and len(words) >= 4:
            latest[tuple(words[:4])] = index
        elif kind in _MARKERS and local_day:
            chosen.add(index)
    return chosen | set(latest.values()) | set(first.values())


def _today(line: str, now: datetime) -> bool:
    try:
        return meter.parse_stamp(line.split(" ", 1)[0]).astimezone().date() == now.astimezone().date()
    except ValueError:
        return False
