"""fleet-monitor-watchdog: the outside check run by the platform scheduler (spec: Daemon Liveness, Outside Watchdog).

It reads state.yaml, wake_log.yaml, and the scheduler's unit state, raises one keyed operator alert per episode,
notes recovery, and notifies through the shared notifier. It never starts, stops, restarts, or signals anything.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from . import admiral_role, alerts, cli_tolerance, eventlog, heartbeat, noidle, notify, sender, units
from .degraded import DegradedStates
from .errors import EXIT_ERROR, FleetError
from .names import FLEET_SYNONYMS, default_fleet, require_fleet
from .noidle_outcome import fleet_cards
from .paths import DECISION_LOG, STATE_FILE, agents_root, config_dir, resolve_tool, state_dir
from .policy import PolicyStore
from .status import STALE_EXIT, read_state
from .wakelog import WakeLog
from .yamlio import dump_yaml

HERDR_SKIP = "herdr-unreachable"
RECOVERED_HEARTBEAT = "RECOVERED fleet-monitor: heartbeat"
COMPONENT = "fleet-monitor-watchdog"
UNPARSEABLE = "alert file unparseable"
EXEMPT_EPISODES = ("daemon-down", "herdr-unreachable")
# Each episode's notification title and what the operator can do (Desktop Notifications, Notifications Carry Detail).
EPISODE_NOTICES = {"daemon-down": ("daemon down", "Inspect and restart the daemon"),
                   "stale-heartbeat": ("daemon heartbeat stale", "Inspect and restart the daemon"),
                   "herdr-unreachable": ("herdr unreachable", "Check that the herdr server is running")}


@dataclass
class Io:
    """Process edges, injected so tests run offline with fakes for the scheduler, notifier, and decision log."""

    env: Mapping[str, str]
    home: Path
    now: Callable[[], float]
    system: str
    units: units.Runner
    proc: sender.ProcRunner
    notify_host: notify.Host
    out: TextIO
    err: TextIO


@dataclass
class Finding:
    """One alert condition this run: its key, whether it holds, the alert text, and quiet-hours exemption."""

    key: str
    active: bool
    reason: str
    urgent: bool
    episode: str = ""


INPUT_EXAMPLE = """fleet: "alpha"
"""


def alert_notice(finding: Finding) -> notify.Notice:
    """Return the notice for an alert just raised: its episode's title and action, and the finding's reason."""
    summary, action = EPISODE_NOTICES[finding.episode]
    return notify.Notice(summary, finding.reason, action)


def recovery_notice(finding: Finding) -> notify.Notice:
    """Return the notice for an alert's end."""
    what = "herdr" if finding.key.startswith(f"{HERDR_SKIP}:") else "daemon"
    return notify.Notice(f"{what} recovered", f"the watchdog saw the {what} recover", "No action is needed")


def herdr_down_since(entries: list[dict]) -> float | None:
    """Return when the trailing run of herdr-unreachable skips began, or None when the latest entry is not one."""
    since = None
    for entry in reversed(entries):
        if entry.get("decision") != "skip" or not str(entry.get("skip_reason", "")).startswith(HERDR_SKIP):
            break
        since = entry.get("time")
    if since is None:
        return None
    return datetime.strptime(str(since), heartbeat.ISO_FORMAT).replace(tzinfo=timezone.utc).timestamp()


class Watchdog:
    """One run for one fleet."""

    def __init__(self, fleet: str, policy: dict, io: Io) -> None:
        self.fleet = fleet
        self.policy = policy
        self.io = io
        self.state_dir = state_dir(io.env, io.home, fleet)
        self.event_log = self.state_dir / eventlog.EVENT_LOG
        self.notifier = notify.Notifier(policy, io.notify_host, self._event, DegradedStates(self.event_log,
                                                                                            self._event))

    def _event(self, text: str) -> None:
        eventlog.append(self.event_log, text, self.io.now(), eventlog.limits(self.policy))

    def findings(self) -> tuple[list[Finding], dict]:
        """Return the daemon-stale and herdr-unreachable conditions and the facts behind them."""
        now = self.io.now()
        state = read_state(self.state_dir / STATE_FILE) or {}
        age = heartbeat.age_seconds(state, now)
        unit = units.daemon_state(self.io.system, self.io.units, self.fleet)
        hb_stale = heartbeat.is_stale(state, now, self.policy["tick_seconds"])
        grace = self.startup_grace(age, unit) if hb_stale else ""
        hb_stale = hb_stale and not grace
        down = unit.enabled and not unit.running
        age_text = "absent or unreadable" if age is None else f"{int(age)}s old"
        stale = Finding(f"daemon-stale:{self.fleet}", hb_stale or down,
                        f"daemon heartbeat {age_text}; {unit.detail}", down,
                        "daemon-down" if down else "stale-heartbeat")
        since = herdr_down_since(WakeLog(self.state_dir, 0).entries())
        note = units.daemon_check_note(self.io.system, unit)
        alive = unit.running or unit.enabled or not hb_stale
        herdr_out = alive and since is not None and now - since >= noidle.window(self.policy)
        herdr = Finding(f"herdr-unreachable:{self.fleet}", herdr_out,
                        "the daemon's herdr calls have failed for one outcome window", True, "herdr-unreachable")
        facts = {"heartbeat_age_seconds": None if age is None else int(age), "daemon": unit.detail,
                 **({"daemon_check": note} if note else {}), **({"startup_grace": grace} if grace else {}),
                 "daemon_stale": stale.active, "herdr_unreachable": herdr.active}
        return [stale, herdr], facts

    def startup_grace(self, age: float | None, unit: units.UnitState) -> str:
        """Return why a missing heartbeat is excused while the running daemon is in its startup grace, else ''."""
        if age is not None or not unit.running:
            return ""
        grace = self.policy.get("watchdog_startup_grace_seconds", 2 * self.policy["tick_seconds"])
        uptime = units.daemon_uptime(self.io.system, self.io.units, self.fleet)
        if uptime is None or uptime >= grace:
            return ""
        return f"daemon started {uptime}s ago; grace {grace}s"

    def run(self) -> tuple[dict, int]:
        """Open or close each finding's alert; return the report and exit 3 while any alert is open."""
        found, facts = self.findings()
        target = self.target()
        actions = [target.sync(self, finding) for finding in found]
        report = {"fleet": self.fleet, **facts, "actions": [action for action in actions if action]}
        return report, STALE_EXIT if any(finding.active for finding in found) else 0

    def target(self) -> "InboxTarget | CardTarget":
        """Return the operator inbox target, or the first captain's decision log when the policy names no inbox."""
        inbox = self.policy.get("operator_inbox") or admiral_role.infrastructure(self.policy).get("operator_inbox")
        if inbox:
            return InboxTarget(Path(inbox))
        tool = resolve_tool(agents_root(self.io.env, self.io.home), *DECISION_LOG)
        return CardTarget(sender.DecisionLog(tool, self.io.proc, self.io.env), self.policy["captains"][0]["work_area"])

    def notify(self, key: str, notice: notify.Notice, where: str, *, urgent: bool) -> None:
        """Send the desktop notification after the alert is written."""
        title, body = notify.message(self.fleet, notice, where, key)
        self.notifier.notify(key, title, body, self.io.now(), urgent=urgent)

    def recovered(self, finding: Finding, where: str, *, exempt: bool) -> str:
        """Note recovery; the recovered notification bypasses quiet hours only for an exempt episode type."""
        if finding.key.startswith("daemon-stale:"):
            self._event(RECOVERED_HEARTBEAT)
        self.notify(finding.key, recovery_notice(finding), where, urgent=exempt)
        return f"closed {finding.key}"

    def degraded(self, enter: bool, detail: str = "") -> None:
        """Record one degraded note per damaged-alert episode; an unwritable event log never stops the run."""
        states = DegradedStates(self.event_log, self._event)
        try:
            if enter:
                states.enter(COMPONENT, UNPARSEABLE, detail)
            else:
                states.leave(COMPONENT, UNPARSEABLE)
        except FleetError:
            pass


class InboxTarget:
    """Alert files in the operator inbox; the open file is the episode record."""

    def __init__(self, inbox: Path) -> None:
        self.inbox = inbox

    def sync(self, dog: Watchdog, finding: Finding) -> str:
        """Open a file for a new episode or close the open one on recovery; return the action taken, or ''."""
        current = alerts.open_alert(self.inbox, finding.key)
        if finding.active and current is None:
            text = (f"Episode: {finding.episode}\n{finding.reason}.\n"
                    f"From: fleet-monitor-watchdog of fleet {dog.fleet}. "
                    "Recommendation: inspect and restart the daemon; the watchdog keeps checking.\n")
            path = alerts.write_alert(self.inbox, finding.key, dog.io.now(), text, dog.io.env)
            dog.notify(finding.key, alert_notice(finding), str(path), urgent=finding.urgent)
            return f"opened {finding.key}"
        if current is None:
            return ""
        text = alerts.read_alert(current)
        if not alerts.is_well_formed(text, finding.key):
            dog.degraded(True, str(current))
        if finding.active:
            return ""
        exempt = any(f"Episode: {episode}\n" in text for episode in EXEMPT_EPISODES)
        closed = alerts.close_alert(current, dog.io.now())
        dog.degraded(False)
        return dog.recovered(finding, str(closed), exempt=exempt)


class CardTarget:
    """The fallback: a keyed card in the first captain's fleet decision log, closed with the card's close command."""

    def __init__(self, decisions: sender.DecisionLog, work_area: str) -> None:
        self.decisions = decisions
        self.work_area = work_area

    def is_open(self, key: str) -> bool:
        """Return whether the fleet decision log holds an open card with this key."""
        cards = fleet_cards(self.decisions.fleet_log(self.work_area))
        return any(card.get("key") == key and card.get("status", "open") == "open" for card in cards)

    def sync(self, dog: Watchdog, finding: Finding) -> str:
        """Open a card for a new episode or close the open one on recovery; return the action taken, or ''."""
        current = self.is_open(finding.key)
        where = str(self.decisions.fleet_log(self.work_area))
        if finding.active and not current:
            code, _, err = self.decisions.open_watchdog_card(self.work_area, finding.key, dog.fleet, finding.reason)
            if code:
                return f"error {finding.key}: decision-log exited {code}: {err.strip()}"
            dog.notify(finding.key, alert_notice(finding), where, urgent=finding.urgent)
            return f"opened {finding.key}"
        if not finding.active and current:
            code, _, err = self.decisions.close_card(self.work_area, finding.key, "The watchdog saw recovery.")
            if code:
                return f"error {finding.key}: decision-log exited {code}: {err.strip()}"
            return dog.recovered(finding, where, exempt=finding.key.startswith("herdr-unreachable:"))
        return ""


def main(argv: list[str], io: Io) -> int:
    """Run one check; exit 0 when healthy, 3 when any alert is open, and 1 on a bad fleet name or policy."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="fleet_monitor_watchdog.py", synonyms=FLEET_SYNONYMS,
                                          checks_after_parse=True,
                                          description="Check that the fleet's fleet-monitor daemon is alive.")
    parser.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    cli_tolerance.arguments_checked()
    try:
        fleet = require_fleet(args.fleet, io.env)
        policy = PolicyStore(config_dir(io.env, io.home, fleet, adopt=True)).load_valid()
        report, code = Watchdog(fleet, policy, io).run()
    except (FleetError, OSError) as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    io.out.write(dump_yaml(report))
    return code
