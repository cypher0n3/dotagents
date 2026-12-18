"""`fleet-monitor status`: the daemon's liveness as YAML, read-only (spec: Daemon Liveness, Heartbeat)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from . import eventlog, heartbeat, notes, notify
from .degraded import DegradedStates
from .eventlog import EVENT_LOG
from .errors import FleetError
from .paths import STATE_FILE, config_dir, state_dir
from .policy import PolicyStore
from .yamlio import load_mapping, plain_mapping

STALE_EXIT = 3


def read_state(path: Path) -> dict | None:
    """Return state.yaml as plain data, or None when it is missing or unreadable."""
    try:
        return plain_mapping(load_mapping(path)) if path.is_file() else None
    except FleetError:
        return None


def notify_report(policy: dict, host: notify.Host, event_log: Path, now: float) -> dict:
    """Return the resolved notification mode, any active notifier degraded state, and the agent notes sent and held
    in the last 24 hours."""
    notifier = notify.Notifier(policy, host, lambda _text: None, DegradedStates(event_log, lambda _text: None))
    try:
        degraded = notify.active_degraded(event_log)
        lines = eventlog.read_since(event_log, now - notes.DAY_SECONDS)
    except FleetError as error:
        degraded, lines = [f"event log unreadable: {error}"], []
    return {**notifier.mode(), "degraded": degraded, "notes": notes.counts(lines, now)}


def status(fleet: str, env: Mapping[str, str], home: Path, now: float, host: notify.Host, *,
           herdr_unit: str = "not checked", daemon_check: str = "") -> tuple[dict, int]:
    """Return the status report and its exit code: 0 when the heartbeat is fresh, 3 when it is stale."""
    policy = PolicyStore(config_dir(env, home, fleet)).load_valid()
    directory = state_dir(env, home, fleet)
    state = read_state(directory / STATE_FILE)
    report = {"fleet": fleet, **heartbeat.report(state, now, policy["tick_seconds"]),
              "notify": notify_report(policy, host, directory / EVENT_LOG, now), "herdr_unit": herdr_unit,
              **({"daemon_check": daemon_check} if daemon_check else {})}
    return report, STALE_EXIT if report["stale"] else 0
