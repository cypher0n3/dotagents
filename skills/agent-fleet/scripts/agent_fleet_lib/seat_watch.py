"""seat-watch: follow herdr seat changes for a bounded lease and keep the hang watch list in step.

The event source is herdr's socket API event subscription (R-FLEET-032): pane and workspace lifecycle events
drive a diff of `herdr agent list`, closed and exited panes are reported GONE with that reason, and a full diff every
reconcile interval catches anything the stream missed; a seat only the listing lost is GONE after hang_watch.miss_ticks
consecutive listings without it. When the stream drops, the watcher polls the listing and retries
the subscription with backoff. Each NEW named seat in a captain's worker workspace is added to its watch list,
and each GONE seat is removed from whichever captain lists it; both go to the event log.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import captain_spaces, cli_tolerance, eventlog, herdr_events, lifetimes
from .degraded import DegradedStates
from .errors import EXIT_ERROR, FleetError, InstanceHeld
from .herdr import Herdr, HerdrUnavailable, Runner, Seat, seats
from .kinds import load_kinds
from .lockfile import single_instance
from .names import FLEET_SYNONYMS, default_fleet, is_safe_name, require_fleet
from .paths import config_dir, state_dir
from .policy import PolicyStore
from .watchlist import WatchEdit, edit_watch, entries_for, entry_key, load_watch
from .workroot import config_for


@dataclass
class Io:
    """Process edges, injected so tests run offline with a fake clock."""

    env: Mapping[str, str]
    home: Path
    herdr_run: Runner
    now: Callable[[], float]
    sleep: Callable[[float], None]
    out: TextIO
    err: TextIO
    subscribe: herdr_events.Subscriber


@dataclass(frozen=True)
class Timing:
    """The lease, in minutes, and the intervals, in seconds."""

    lease_minutes: int = 30
    poll_seconds: int = 10
    reconcile_seconds: int = 60
    retry_max_seconds: int = 300


# The event stream signals its own error; HerdrUnavailable also covers a subscriber that wraps the herdr CLI.
STREAM_DOWN = (HerdrUnavailable, herdr_events.EventStreamError)
COMPONENT = "seat-watch"
INSTANCE_LOCK = "seat-watch"
LISTING_DOWN = "herdr listing unavailable"
EVENTS_DOWN = "herdr events unavailable, polling the listing"


class Watcher:
    """One fleet's seat watch for one lease."""

    def __init__(self, fleet: str, io: Io) -> None:
        self.io = io
        self.store = PolicyStore(config_dir(io.env, io.home, fleet, adopt=True))
        self.policy = self.store.load_valid()
        self.log_path = state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG
        self.herdr = Herdr(io.herdr_run)
        self.by_workspace: dict[str, str] = {}
        self.noted: set[str] = set()
        self.remapped = False
        reserved = [captain["name"] for captain in self.policy["captains"]]
        for role in ("quartermaster", "admiral"):
            if role in self.policy:
                reserved.append(self.policy[role]["name"])
        self.reserved = frozenset(reserved)
        self.known: dict[str, Seat] | None = None
        self.released: set[str] = set()
        self.misses: dict[str, int] = {}
        self.down = False
        self.degraded = DegradedStates(self.log_path, self._event)

    def live(self) -> dict[str, Seat]:
        """Return the watchable named seats by name."""
        listing = seats(self.herdr.agents(), load_kinds(None))
        reserved = {name.casefold() for name in self.reserved}
        current = {}
        configured = {}
        for captain in self.policy["captains"]:
            work = Path(captain["work_area"])
            configured.update(config_for(self.io.env, work, work_root=work).entries)
        names = {}
        for seat in listing:
            if lifetimes.ephemeral_seat(configured, seat.name, seat.kind):
                continue
            if not is_safe_name(seat.name.lower()):
                continue
            previous = names.setdefault(seat.name.casefold(), seat.name)
            if previous != seat.name:
                raise FleetError(f"agent names differ only in case: {previous} and {seat.name}")
            if seat.name.casefold() not in reserved:
                current[seat.name] = seat
        return current

    def _map_workspaces(self) -> None:
        """Map each worker workspace to its captain, resolving worker labels now, and note each missing label once.

        A workspace two captains list is owned by neither and noted, and the lease goes on.
        """
        captains = self.policy["captains"]
        labelled = any(captain_spaces.listed(captain, "worker_workspace_label") for captain in captains)
        try:
            rows, error = (self.herdr.workspaces() if labelled else []), ""
        except HerdrUnavailable as failure:
            rows, error = [], str(failure)
        found_owners = captain_spaces.worker_owners(captains, rows, error)
        mapped = {space: name for space, (name, _label) in found_owners.owners.items()}
        self.remapped = mapped != self.by_workspace
        self.by_workspace = mapped
        found = {captain_spaces.captain_note(name, note.removeprefix("degraded: "))
                 for name, items in found_owners.notes.items() for note in items}
        found.update(captain_spaces.captain_note(name, text) for name, text in found_owners.conflicts.items())
        for note in sorted(found - self.noted):
            self._note(f"{note}; skipped")
        self.noted = found

    def _event(self, text: str) -> None:
        line = eventlog.append(self.log_path, text, self.io.now(), eventlog.limits(self.policy))
        print(line[2:], file=self.io.out)

    def _edit(self, action: str, captain: str, name: str) -> None:
        edit = WatchEdit(action, captain, name, datetime.fromtimestamp(self.io.now()), self.policy["backups"]["keep"])
        edit_watch(self.store.hang_watch_path(self.policy), edit)

    def seat_new(self, seat: Seat) -> None:
        """Add a new seat to the captain whose worker workspace holds it."""
        captain = self.by_workspace.get(seat.workspace)
        if captain is None:
            self._event(f"seat-new {seat.name} in {seat.workspace}: no captain has this worker workspace; not watched")
            return
        self._edit("add", captain, seat.name)
        self._event(f"seat-new {seat.name} in {seat.workspace}: watch add under {captain}")

    def seat_gone(self, name: str, reason: str = "") -> None:
        """Remove a gone seat from every captain that lists it; reason names the event that said so."""
        watch = load_watch(self.store.hang_watch_path(self.policy))
        captains = [captain for captain, names in watch.items()
                    if entry_key(name) in {entry_key(value) for value in names}]
        for captain in captains:
            self._edit("remove", captain, name)
        suffix = f"; reason {reason}" if reason else ""
        self._event(f"seat-gone {name}: watch remove under {', '.join(captains) or 'no captain'}{suffix}")

    def reconcile(self, live: dict[str, Seat]) -> None:
        """Add every live seat in a worker workspace that its captain does not watch yet."""
        watch = load_watch(self.store.hang_watch_path(self.policy))
        for seat in live.values():
            captain = self.by_workspace.get(seat.workspace)
            if captain is not None and entry_key(seat.name) not in {
                    entry_key(name) for name in entries_for(watch, captain)}:
                self.seat_new(seat)

    def _listing(self) -> dict[str, Seat] | None:
        """Return the live seats less those an agent release already reported, or None while herdr is down."""
        try:
            current = self.live()
        except HerdrUnavailable as error:
            if not self.down:
                self._note(f"herdr listing unavailable; keeping the last known seats ({error})")
            self.down = True
            self.degraded.enter(COMPONENT, LISTING_DOWN, str(error))
            return None
        if self.down:
            self._note("herdr listing is back")
            self.down = False
        self.degraded.leave(COMPONENT, LISTING_DOWN)
        self._map_workspaces()
        self.released &= {seat.pane for seat in current.values()}
        return {name: seat for name, seat in current.items() if seat.pane not in self.released}

    def diff(self) -> None:
        """Log every seat that appeared or vanished since the last listing; the first listing reconciles instead."""
        current = self._listing()
        if current is None:
            return
        if self.known is None:
            self.known = current
            self.reconcile(current)
            return
        known = {name.casefold() for name in self.known}
        for name in sorted(name for name in current if name.casefold() not in known):
            self.seat_new(current[name])
        if self.remapped:
            self.reconcile(current)
        missing = self._count_misses(current)
        gone = sorted(name for name in missing if self.misses[name] >= self.policy["hang_watch"]["miss_ticks"])
        self.known = {**{name: self.known[name] for name in missing if name not in gone}, **current}
        for name in gone:
            del self.misses[name]
            self.seat_gone(name)

    def _count_misses(self, current: dict[str, Seat]) -> list[str]:
        """Count one more consecutive miss for each known seat the listing lacks; reset the listed ones."""
        live = {name.casefold() for name in current}
        for name in list(self.misses):
            if name.casefold() in live:
                self.misses.pop(name, None)
        missing = sorted(name for name in self.known if name.casefold() not in live)
        for name in missing:
            self.misses[name] = self.misses.get(name, 0) + 1
        return missing

    def _gone_where(self, reason: str, match: Callable[[Seat], bool]) -> None:
        """Report every known seat that match selects as GONE for reason, and forget it."""
        if self.known is None:
            return
        for name in sorted(name for name, seat in self.known.items() if match(seat)):
            del self.known[name]
            self.misses.pop(name, None)
            self.seat_gone(name, reason)

    def on_event(self, event: dict) -> None:
        """Apply one herdr event: a closed, exited, or released seat is GONE with a reason; others reread the list."""
        kind = event.get("event")
        data = event.get("data") or {}
        pane = data.get("pane_id")
        if kind == "pane_agent_detected" and data.get("released"):
            self.released.add(pane)
            status = data.get("final_status")
            self._gone_where(f"released (final status {status})" if status else "released",
                             lambda seat: seat.pane == pane)
            return
        self.released.discard(pane)
        if kind in ("pane_closed", "pane_exited"):
            self._gone_where(kind.removeprefix("pane_"), lambda seat: seat.pane == pane)
        elif kind == "workspace_closed":
            self._gone_where("closed", lambda seat: seat.workspace == data.get("workspace_id"))
        else:
            self.diff()

    def _note(self, text: str) -> None:
        print(f"seat-watch: {text}", file=self.io.out)

    def _follow(self, stream: herdr_events.EventStream, end: float, reconcile_seconds: int) -> bool:
        """Apply events until the lease ends (True) or the stream drops (False), diffing every reconcile interval."""
        next_reconcile = self.io.now() + reconcile_seconds
        while self.io.now() < end:
            if self.io.now() >= next_reconcile:
                self.diff()
                next_reconcile = self.io.now() + reconcile_seconds
            try:
                event = stream.next(min(next_reconcile, end) - self.io.now())
            except STREAM_DOWN as error:
                self._note(f"event stream dropped ({error})")
                return False
            if event is not None:
                self.on_event(event)
        return True

    def _poll(self, until: float, poll_seconds: int) -> None:
        """Diff the listing every poll_seconds until the until time."""
        while self.io.now() < until:
            self.io.sleep(min(poll_seconds, until - self.io.now()))
            self.diff()

    def run(self, timing: Timing) -> None:
        """Reconcile, then follow herdr events until the lease ends, polling while the subscription is down."""
        end = self.io.now() + timing.lease_minutes * 60
        self.diff()
        retry = timing.poll_seconds
        polling = False
        while self.io.now() < end:
            try:
                stream = self.io.subscribe()
            except STREAM_DOWN as error:
                self._note(f"polling every {timing.poll_seconds} s; retrying events in {retry} s ({error})")
                self.degraded.enter(COMPONENT, EVENTS_DOWN, str(error))
                polling = True
                self._poll(min(self.io.now() + retry, end), timing.poll_seconds)
                retry = min(retry * 2, timing.retry_max_seconds)
                continue
            if polling:
                self._note("resubscribed to herdr events")
                self.diff()
            self.degraded.leave(COMPONENT, EVENTS_DOWN)
            polling, retry = False, timing.poll_seconds
            try:
                if self._follow(stream, end, timing.reconcile_seconds):
                    return
            finally:
                stream.close()


INPUT_EXAMPLE = """fleet: "alpha"
lease-minutes: 30
poll-seconds: 5
"""


def _positive(text: str) -> int:
    """Parse an interval or lease value, which must be 1 or more."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def held(fleet: str) -> Callable[[str], InstanceHeld]:
    """Return the refusal for a second watcher on fleet, which leaves the running one alone."""
    return lambda reason: InstanceHeld(f"another seat-watch already watches fleet {fleet}; this one exits without "
                                       f"watching ({reason})")


def main(argv: list[str], io: Io) -> int:
    """Run one lease as the fleet's one watcher.

    A bad policy is exit 1 and a running watcher is exit 3; a herdr outage is ridden out.
    """
    defaults = Timing()
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="seat_watch.py", description="Follow herdr seat changes for a lease.",
                                          synonyms=FLEET_SYNONYMS, checks_after_parse=True)
    parser.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    parser.add_argument("--lease-minutes", type=_positive, default=defaults.lease_minutes,
                        help=f"How long this run watches (default: {defaults.lease_minutes})")
    parser.add_argument("--poll-seconds", type=_positive, default=defaults.poll_seconds,
                        help=f"Listing interval while the event stream is down (default: {defaults.poll_seconds})")
    parser.add_argument("--reconcile-seconds", type=_positive, default=defaults.reconcile_seconds,
                        help=f"Full listing diff interval while subscribed (default: {defaults.reconcile_seconds})")
    parser.add_argument("--retry-max-seconds", type=_positive, default=defaults.retry_max_seconds,
                        help=f"Longest wait between subscription retries (default: {defaults.retry_max_seconds})")
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    cli_tolerance.arguments_checked()
    timing = Timing(args.lease_minutes, args.poll_seconds, args.reconcile_seconds, args.retry_max_seconds)
    try:
        fleet = require_fleet(args.fleet, io.env)
        with single_instance(state_dir(io.env, io.home, fleet) / INSTANCE_LOCK, held(fleet)):
            Watcher(fleet, io).run(timing)
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    return 0
