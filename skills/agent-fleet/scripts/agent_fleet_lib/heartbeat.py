"""The daemon heartbeat in state.yaml and its staleness check (spec: Daemon Liveness, Heartbeat; R-FLEET-060)."""

from __future__ import annotations

from datetime import datetime, timezone

KEY = "heartbeat"
NEXT_KEY = "next_tick_due"
MAX_SLEEP_SECONDS = 3600
ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _stamp(state: dict, key: str) -> float | None:
    value = state.get(key) if isinstance(state, dict) else None
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, ISO_FORMAT).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def age_seconds(state: dict, now: float) -> float | None:
    """Return the heartbeat's age in seconds, or None when it is absent or unreadable."""
    recorded = _stamp(state, KEY)
    return None if recorded is None else max(now - recorded, 0.0)


def stale_after(state: dict, tick_seconds: float) -> float:
    """Return the age past which the heartbeat is stale: the planned sleep plus one tick of margin.

    The planned sleep is next_tick_due less the heartbeat, at least one tick and at most MAX_SLEEP_SECONDS, so the
    herdr backoff never reads as a stall and a hung daemon cannot hide past the cap.
    """
    recorded, due = _stamp(state, KEY), _stamp(state, NEXT_KEY)
    sleep = tick_seconds if recorded is None or due is None else due - recorded
    return min(max(sleep, tick_seconds), MAX_SLEEP_SECONDS) + tick_seconds


def is_stale(state: dict, now: float, tick_seconds: float) -> bool:
    """Return whether the heartbeat is stale: older than stale_after, absent, or unreadable."""
    age = age_seconds(state, now)
    return age is None or age > stale_after(state, tick_seconds)


def stale_warning(state: dict, now: float, tick_seconds: float) -> str:
    """Return the tick's `heartbeat-stale: <age>` warning when the previous heartbeat is too old, else ''.

    A daemon that never wrote a heartbeat has no gap to report, so an absent heartbeat gives no warning here.
    """
    age = age_seconds(state, now)
    if age is None or not is_stale(state, now, tick_seconds):
        return ""
    return f"heartbeat-stale: {int(age)}"


def report(state: dict | None, now: float, tick_seconds: float) -> dict:
    """Return the status fields: heartbeat, age_seconds, tick_seconds, and stale."""
    state = state if isinstance(state, dict) else {}
    age = age_seconds(state, now)
    return {"heartbeat": state.get(KEY) if age is not None else None,
            "age_seconds": int(age) if age is not None else None,
            "tick_seconds": tick_seconds, "stale": is_stale(state, now, tick_seconds)}
