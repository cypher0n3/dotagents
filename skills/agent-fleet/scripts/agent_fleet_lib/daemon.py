"""The fleet-monitor daemon: start checks, hot reload, herdr backoff, and the per-lead tick loop."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from fleet_config.registration import register

from . import (backends, coordinator_tick, degraded, eventlog, fleet_config, heartbeat, lead_find,
               lead_tick, noidle_lead, note_send, notify, sender)
from .degraded import DegradedStates
from .errors import ConfigFatal, FleetError
from .herdr import Herdr, HerdrUnavailable, seats
from .kinds import load_kinds
from .lockfile import locked
from .paths import STATE_FILE, find_config_dir
from .policy import PolicyStore, board_path, ignored_settings, require_valid
from .wakefile import tidy_inbox, utc_iso
from .wakelog import Entry, WakeLog
from .watchlist import load_watch
from .workroot import config_for
from .yamlio import load_mapping, plain_mapping, write_checked

COMPONENT = "fleet-monitor"
HERDR_DOWN = "herdr unreachable, backing off"
MAX_BACKOFF = heartbeat.MAX_SLEEP_SECONDS
STOP_POLL_SECONDS = 0.5
# The wake log's rotation size until start() reads log.max_entries from the policy.
INITIAL_LOG_ENTRIES = 2000


class StopFlag:
    """A stop request: a signal handler only sets it, and the daemon checks it between leads and while it sleeps."""

    def __init__(self) -> None:
        self.reason = ""

    def request(self, reason: str) -> None:
        """Record the first stop reason; a later request changes nothing."""
        self.reason = self.reason or reason

    def __bool__(self) -> bool:
        return bool(self.reason)

    def wait(self, seconds: float) -> None:
        """Sleep up to seconds, returning within STOP_POLL_SECONDS of a stop request."""
        deadline = time.monotonic() + seconds
        while not self and time.monotonic() < deadline:
            time.sleep(min(STOP_POLL_SECONDS, max(deadline - time.monotonic(), 0)))


@dataclass
class Deps:
    """The daemon's edges, injected so tests use fakes and a fake clock."""

    herdr: Herdr
    gate: sender.Gate
    decisions: sender.DecisionLog
    profiles: dict
    now: Callable[[], float]
    sleep: Callable[[float], None]
    env: Mapping[str, str]
    stop: StopFlag = field(default_factory=StopFlag)
    notify_host: notify.Host | None = None


class Daemon:
    """One fleet's daemon instance; state and log live under its XDG state directory."""

    def __init__(self, fleet: str, store: PolicyStore, state_dir: Path, deps: Deps) -> None:
        self.fleet = fleet
        self.store = store
        self.state_path = state_dir / STATE_FILE
        self.deps = deps
        self.policy: dict = {}
        self.state: dict = {}
        self.log = WakeLog(state_dir, INITIAL_LOG_ENTRIES)
        self.event_log = state_dir / eventlog.EVENT_LOG
        self.degraded = DegradedStates(self.event_log, self._event)
        self.backoff = 0.0
        self.need_sweep = True
        self.unswept: set[str] = set()
        self.reload_error = ""
        self.noted: set[str] = set()
        self.degraded_warnings: list[str] = []
        self.pane_bad: dict[str, float] = {}
        self.lead_missing: dict[str, dict] = {}
        self.rename_ok = True
        self.instance_tried: dict[str, float] = {}
        self.heartbeat_warning = ""

    def start(self) -> None:
        """Validate the policy and load state; any failure is configuration-fatal."""
        try:
            self.policy = self.store.load_valid()
            self.state = plain_mapping(load_mapping(self.state_path)) if self.state_path.is_file() else {}
        except FleetError as error:
            raise ConfigFatal(str(error)) from error
        self.state.setdefault("leads", {})
        unresolved = self.state.setdefault("unresolved_wakes", [])
        for pending in (self.state.get("pending_wake") or {}).values():
            if pending["id"] not in unresolved:
                unresolved.append(pending["id"])
        self.rename_ok = self.deps.herdr.rename_available()
        self.log.max_entries = self.policy["log"]["max_entries"]

    def _event(self, text: str) -> None:
        eventlog.append(self.event_log, text, self.deps.now(), eventlog.limits(self.policy))

    def _record_state(self, change: Callable[..., None], *args: str) -> None:
        """Apply a degraded-state change; an event log that cannot be written is an error entry, never a stop."""
        if problem := degraded.record_change(change, *args):
            self.log.append(self._entry("error", problem))

    def _entry(self, decision: str, reason: str, lead: str = "") -> Entry:
        return Entry(time=utc_iso(self.deps.now()), decision=decision, lead=lead, skip_reason=reason)

    def reload(self) -> None:
        """Hot-reload the policy; keep the last good one on an invalid edit and reset a changed lead's state."""
        self._follow_move()
        try:
            policy = require_valid(self.store.load(), str(self.store.policy_path))
        except FleetError as error:
            if str(error) != self.reload_error:
                self.reload_error = str(error)
                self.log.append(self._entry("error", f"policy reload rejected, keeping the last good policy: {error}"))
            return
        self.reload_error = ""
        self.policy = policy
        self.log.max_entries = policy["log"]["max_entries"]
        current = {lead["name"]: lead["work_area"] for lead in policy["leads"]}
        leads = self.state["leads"]
        for name in list(leads):
            if current.get(name) != leads[name].get("work_area"):
                del leads[name]
        for name, work_area in current.items():
            leads.setdefault(name, {"work_area": work_area})

    def _read_fleet(self) -> list | None:
        """Read herdr; on failure enter or extend the backoff and return None."""
        try:
            agents = self.deps.herdr.agents()
        except HerdrUnavailable as error:
            self.backoff = min(max(self.backoff * 2, self.policy["tick_seconds"]), MAX_BACKOFF)
            self.need_sweep = True
            self._record_state(self.degraded.enter, COMPONENT, HERDR_DOWN, str(error))
            self._append(self._entry("skip", f"herdr-unreachable: {error}; next try in {self.backoff:g}s"))
            return None
        if self.backoff:
            self._reset_baselines()
        self.backoff = 0.0
        self._record_state(self.degraded.leave, COMPONENT, HERDR_DOWN)
        return agents

    def _reset_baselines(self) -> None:
        """Restart every unchanged-output clock so herdr downtime is never read as a stall."""
        now = self.deps.now()
        for record in self.state["leads"].values():
            for agent in (record.get("agents") or {}).values():
                agent["since"] = now

    def _sweep(self) -> None:
        """Drop saved fleet-monitor messages and tidy wake files for every lead (startup and after recovery).

        A missing lead stays unswept and does not skip the other leads.
        """
        prompting = self.policy["prompting"]
        protected = frozenset(self.state.get("unresolved_wakes") or [])
        pending: set[str] = set()
        for lead in self.policy["leads"]:
            if self.deps.gate.sweep(lead["name"]) == sender.LEAD_MISSING:
                pending.add(lead["name"])
            tidy_inbox(Path(lead["inbox"]), self.deps.now(), prompting["wake_file_ttl_seconds"],
                       prompting["wake_file_retention_days"], False, protected=protected)
        self.unswept = pending
        self.need_sweep = False

    def _retry_pending_sweeps(self, ctx: lead_tick.Context, lead: dict) -> None:
        """Sweep this lead if it has returned in its resolved workspace, before this tick can wake it."""
        name = lead["name"]
        if name not in self.unswept or not _lead_returned(ctx, lead):
            return
        if self.deps.gate.sweep(name) != sender.LEAD_MISSING:
            self.unswept.discard(name)

    def _context(self, agents: list, kinds: dict) -> lead_tick.Context:
        now = self.deps.now()
        watch_path = self.store.hang_watch_path(self.policy)
        reserved = frozenset(lead["name"] for lead in self.policy["leads"]) | frozenset(
            [self.policy["coordinator"]["name"]] if "coordinator" in self.policy else [])
        return lead_tick.Context(
            fleet=self.fleet, policy=self.policy, kinds=kinds, seats=seats(agents, kinds), watch=load_watch(watch_path),
            reserved=reserved, herdr=self.deps.herdr, gate=self.deps.gate, decisions=self.deps.decisions,
            profiles=self.deps.profiles, watch_path=watch_path, now=now, time=utc_iso(now), degraded=self.degraded,
            event=self._event, event_log=self.event_log, degraded_warnings=self.degraded_warnings, noted=self.noted,
            outcome_checks=self.state.setdefault("outcome_checks", {}), pane_bad=self.pane_bad,
            lead_missing=self.lead_missing, anchors=self.state.setdefault("lead_anchor", {}),
            rename_ok=self.rename_ok, instance_tried=self.instance_tried,
            registry_path=backends.registry_path(self.policy, self.deps.env), env=self.deps.env,
            notifier=self._notifier(),
            pending_wakes=self.state.setdefault("pending_wake", {}),
            unresolved_wakes=self.state.setdefault("unresolved_wakes", []))

    def _notifier(self) -> notify.Notifier:
        host = self.deps.notify_host or notify.real_host(self.deps.env)
        return notify.Notifier(self.policy, host, self._event, self.degraded)

    def tick(self) -> None:
        """Run one tick: reload, read the fleet, run every lead and the coordinator duties, save state.

        Every tick that completes records the heartbeat, a herdr-unreachable skip included, and a stale previous one
        warns in this tick's entries and wakes.
        """
        self.reload()
        self.heartbeat_warning = heartbeat.stale_warning(self.state, self.deps.now(), self.policy["tick_seconds"])
        agents = self._read_fleet()
        if agents is None:
            self._beat()
            self._save_state()
            return
        if self.need_sweep:
            self._sweep()
        self.degraded_warnings = [*([self.heartbeat_warning] if self.heartbeat_warning else []),
                                  *self._degraded_warnings(), *ignored_settings(self.policy)]
        try:
            lead_entries: list[Entry] = []
            for lead in self.policy["leads"]:
                if self.deps.stop:
                    return
                for entry in self._lead_entries(lead, agents):
                    self._append(entry)
                    lead_entries.append(entry)
            if "coordinator" in self.policy and not self.deps.stop:
                for entry in self._coordinator_entries(agents, lead_entries):
                    self._append(entry)
            if not self.deps.stop:
                for entry in self._held_note_entries():
                    self._append(entry)
            self._beat()
        finally:
            self._save_state()

    def _beat(self) -> None:
        """Record the heartbeat and the planned next wake for a tick that completes; a stopped tick records none."""
        if not self.deps.stop:
            now = self.deps.now()
            self.state[heartbeat.KEY] = utc_iso(now)
            self.state[heartbeat.NEXT_KEY] = utc_iso(now + self._sleep_seconds())

    def _append(self, entry: Entry) -> None:
        """Log one of this tick's entries, carrying the stale-heartbeat warning when the tick has one."""
        if self.heartbeat_warning and self.heartbeat_warning not in entry.warnings:
            entry.warnings = [self.heartbeat_warning, *entry.warnings]
        entry.warnings.extend(note for note in ignored_settings(self.policy) if note not in entry.warnings)
        self.log.append(entry)

    def _degraded_warnings(self) -> list[str]:
        """Return this tick's wake-file warnings for every active degraded state, read once from the event log."""
        try:
            return self.degraded.warnings()
        except FleetError as error:
            return [f"degraded states unreadable: {error}"]

    def _save_state(self) -> None:
        """Write state.yaml, so the wake stamps already recorded this tick survive even a fatal exit."""
        with locked(self.state_path):
            write_checked(self.state_path, self.state)

    def _lead_config(self, lead: dict) -> fleet_config.FleetConfig:
        """Return the lead's fleet configuration. An unreadable file still lets the tick run.

        The backend section names that error on the wake and counts the work area's agents as cloud.
        """
        work = Path(lead["work_area"])
        try:
            config = config_for(self.deps.env, work, work_root=work)
            config.ensure_agents()
            return config
        except FleetError as error:
            if isinstance(error.__cause__, fleet_config.FleetSelectionError):
                raise ConfigFatal(str(error)) from error
            return fleet_config.FleetConfig(work)

    def _lead_entries(self, lead: dict, agents: list) -> list[Entry]:
        record = self.state["leads"].setdefault(lead["name"], {"work_area": lead["work_area"]})
        try:
            config = self._lead_config(lead)
            ctx = replace(self._context(agents, load_kinds(config.kinds)), board=board_path(self.policy, config))
            if config.project_path is not None:
                workspace, warnings = lead_find.lead_workspace(ctx, lead)
                scope = {workspace, str(lead.get("worker_workspace_id") or "")} - {""}
                if not warnings:
                    register(config, agents, scope)
        except (FleetError, fleet_config.FleetConfigError) as error:
            if isinstance(error, ConfigFatal):
                raise
            return [self._entry("error", str(error), lead["name"])]
        self._retry_pending_sweeps(ctx, lead)
        return [*lead_tick.run_lead(ctx, lead, record), *noidle_lead.check_lead(ctx, lead),
                *noidle_lead.check_missing_lead(ctx, lead)]

    def _coordinator_entries(self, agents: list, lead_entries: list[Entry]) -> list[Entry]:
        """Run the coordinator duties; a FleetError is an error entry, as for a lead, and ConfigFatal still stops."""
        try:
            return coordinator_tick.run(self._context(agents, load_kinds(None)), self.state, self.deps.env,
                                        lead_entries)
        except FleetError as error:
            if isinstance(error, ConfigFatal):
                raise
            return [self._entry("error", str(error), self.policy["coordinator"]["name"])]

    def _held_note_entries(self) -> list[Entry]:
        """Show the agent notes held for quiet hours once they end (Desktop Notifications, Levels).

        Any failure is an error entry, so held-note delivery never stops the tick or skips its heartbeat.
        """
        try:
            logs = [self.deps.decisions.fleet_log(lead["work_area"]) for lead in self.policy["leads"]]
            fleet = note_send.Fleet(self.fleet, self.policy, logs, self.event_log, self._notifier())
            results = note_send.deliver_held(fleet, self.deps.now())
        except (FleetError, OSError, ValueError, KeyError) as error:
            return [self._entry("error", f"held notes not sent: {error}")]
        return [self._entry("skip", f"held-note: {result}") for result in results]

    def _follow_move(self) -> None:
        """Read the policy folder where another tool moved it (docs/specs/config-paths.md, A Running Daemon)."""
        if self.store.exists():
            return
        directory = find_config_dir(self.deps.env, None, self.fleet)
        if directory != self.store.directory:
            self.store = PolicyStore(directory)

    def stop(self, why: str) -> None:
        """Log that the daemon is stopping and save its state, if it got far enough to load any."""
        self.log.append(self._entry("skip", f"stopping: {why}"))
        if self.state:
            self._save_state()

    def run(self, max_ticks: int | None = None) -> None:
        """Start, then tick forever (or max_ticks times), sleeping tick_seconds or the herdr backoff.

        A stop request ends the run before the next lead or tick; the send under way finishes first.
        """
        if self.deps.stop:
            return
        self.start()
        self.reload()
        count = 0
        while not self.deps.stop and (max_ticks is None or count < max_ticks):
            self.tick()
            count += 1
            if not self.deps.stop:
                self.deps.sleep(self._sleep_seconds())

    def _sleep_seconds(self) -> float:
        return self.backoff or self.policy["tick_seconds"]


def _lead_returned(ctx: lead_tick.Context, lead: dict) -> bool:
    """Return whether herdr lists the lead in the workspace lead lookup resolves.

    A label herdr does not list, or a workspace list that cannot be read, is not a return.
    """
    workspace, notes = lead_find.lead_workspace(ctx, lead)
    if notes or not workspace:
        return False
    name = lead["name"]
    return any(seat.name.casefold() == name.casefold() and seat.workspace == workspace for seat in ctx.seats)


def load_profiles(herdr_send: Path) -> dict:
    """Return the herdr skill's TUI profiles from assets/tui-profiles.json beside its scripts directory."""
    path = herdr_send.parent.parent / "assets" / "tui-profiles.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigFatal(f"cannot read herdr TUI profiles {path}: {error}") from error
