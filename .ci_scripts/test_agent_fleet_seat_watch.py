#!/usr/bin/env python3
"""Tests for seat-watch and the event log writer, against a fake herdr listing and a fake clock."""

from __future__ import annotations

import copy
import contextlib
import io
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, agent, agent_list_json, lib, make_work_root, run_script, script
from scratch_env import make_temp_dir

eventlog = lib("eventlog")
event_log_cli = lib("event_log_cli")
seat_watch = lib("seat_watch")
policy_mod = lib("policy")
yamlio = lib("yamlio")
errors = lib("errors")
herdr_mod = lib("herdr")


class Fleet:
    """A fleet policy under temp XDG dirs, with a scripted sequence of herdr listings."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.env = {"HOME": str(base), "XDG_CONFIG_HOME": str(base / "cfg"), "XDG_STATE_HOME": str(base / "st")}
        self.config = base / "cfg" / "agent-fleet" / "fleets" / "alpha"
        self.log = base / "st" / "fleet-monitor" / "alpha" / "event_log.yaml"
        self.policy = copy.deepcopy(policy_mod.DEFAULT_POLICY)
        self.policy["captains"] = [policy_mod.new_captain("work_area", str(make_work_root(base)), NO_XDG_ENV)]
        self.write_policy()
        self.listings: list[list[dict]] = []
        self.clock = 1_800_000_000.0
        self.streams: list = []

    def write_policy(self) -> None:
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "policy.yaml").write_text(yamlio.dump_yaml(self.policy), encoding="utf-8")

    def herdr_run(self, argv: list[str]) -> str:
        if not self.listings:
            raise herdr_mod.HerdrUnavailable("herdr is not running")
        listing = self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]
        if isinstance(listing, Exception):
            raise listing
        return agent_list_json(*listing)

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def io(self) -> seat_watch.Io:
        return seat_watch.Io(env=self.env, home=self.base, herdr_run=self.herdr_run, now=lambda: self.clock,
                             sleep=self.sleep, out=io.StringIO(), err=io.StringIO(), subscribe=self.subscribe)

    def subscribe(self):
        """Hand out the next scripted stream; with none left, the subscription fails."""
        if not self.streams:
            raise herdr_mod.HerdrUnavailable("no event socket")
        script_items = self.streams.pop(0)
        if isinstance(script_items, Exception):
            raise script_items
        return FakeStream(self, script_items)

    def watch(self) -> dict:
        path = self.config / "hang_watch.yaml"
        return yamlio.plain(yamlio.load_mapping(path)) if path.is_file() else {}

    def events(self) -> list[str]:
        """Return the seat events, leaving out the DEGRADED and RECOVERED lines the degraded tests check."""
        lines = yamlio.plain(yamlio.load_yaml(self.log)) if self.log.is_file() else []
        return [line for line in lines if not line.split(" ", 1)[1].startswith(("DEGRADED ", "RECOVERED "))]


class FakeStream:
    """A scripted event stream: a dict is an event, None is a quiet wait, a callable changes the listing,
    and the end of the script is a dropped stream."""

    def __init__(self, fleet: Fleet, script_items: list) -> None:
        self.fleet = fleet
        self.items = list(script_items)
        self.closed = False

    def next(self, timeout: float):
        while self.items and callable(self.items[0]):
            self.items.pop(0)()
        if not self.items:
            raise herdr_mod.HerdrUnavailable("herdr closed the event stream")
        item = self.items.pop(0)
        if item is None:
            self.fleet.clock += timeout
        return item

    def close(self) -> None:
        self.closed = True


class SeatWatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.fleet = Fleet(temp)

    def run_watch(self, argv: list[str] | None = None) -> tuple[int, seat_watch.Io]:
        streams = self.fleet.io()
        code = seat_watch.main(argv or ["--fleet", "alpha", "--lease-minutes", "1", "--poll-seconds", "20"], streams)
        return code, streams

    def test_reconcile_adds_unwatched_seats_in_worker_workspaces(self) -> None:
        self.fleet.listings = [[agent("w1:p1", "captain"), agent("w1:p2", "coder"), agent("w9:p1", "other"),
                                agent("w1:p3", "")]]
        code, streams = self.run_watch()
        self.assertEqual(code, 0)
        self.assertEqual(self.fleet.watch(), {"captain": ["coder"]})
        self.assertEqual(len(self.fleet.events()), 1)
        self.assertIn("seat-new coder in w1: watch add under captain", self.fleet.events()[0])
        self.assertIn("seat-new coder", streams.out.getvalue())

    def test_new_and_gone_seats_during_the_lease(self) -> None:
        base = [agent("w1:p1", "captain")]
        self.fleet.listings = [base, [*base, agent("w1:p2", "coder"), agent("w9:p1", "stray")], base]
        code, _ = self.run_watch(["--fleet", "alpha", "--lease-minutes", "2", "--poll-seconds", "20"])
        self.assertEqual(code, 0)
        self.assertEqual(self.fleet.watch(), {})
        events = self.fleet.events()
        self.assertEqual([e.split(" ", 1)[1] for e in events], [
            "seat-new coder in w1: watch add under captain",
            "seat-new stray in w9: no captain has this worker workspace; not watched",
            "seat-gone coder: watch remove under captain",
            "seat-gone stray: watch remove under no captain"])
        self.assertEqual(self.fleet.events()[2].split(" ", 1)[0], eventlog.stamp(1_800_000_000.0 + 80))
        self.assertEqual(self.fleet.clock, 1_800_000_000.0 + 120)

    def test_seat_is_gone_only_after_miss_ticks_consecutive_misses(self) -> None:
        base, coder = [agent("w1:p1", "captain")], agent("w1:p2", "coder")
        self.fleet.listings = [[*base, coder], base, [*base, coder], base, base, base]
        code, _ = self.run_watch(["--fleet", "alpha", "--lease-minutes", "2", "--poll-seconds", "20"])
        self.assertEqual(code, 0)
        stamps = [e.split(" ", 2)[:2] for e in self.fleet.events()]
        self.assertEqual(stamps, [[eventlog.stamp(1_800_000_000.0), "seat-new"],
                                  [eventlog.stamp(1_800_000_000.0 + 100), "seat-gone"]])
        self.assertEqual(self.fleet.watch(), {})

    def test_quartermaster_seat_is_never_watched(self) -> None:
        self.fleet.policy["quartermaster"] = {
            "name": "coord", "inbox": "/c", "operator_inbox": "/c", "urgent_push": [],
            "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.fleet.write_policy()
        self.fleet.listings = [[agent("w1:p1", "coord")]]
        self.assertEqual(self.run_watch()[0], 0)
        self.assertEqual(self.fleet.events(), [])

    def test_herdr_outage_keeps_the_watch_running(self) -> None:
        down = herdr_mod.HerdrUnavailable("herdr agent list failed: server_not_running")
        base, coder, tester = [agent("w1:p1", "captain")], agent("w1:p2", "coder"), agent("w1:p3", "tester")
        self.fleet.policy["hang_watch"]["miss_ticks"] = 2
        self.fleet.write_policy()
        self.fleet.listings = [down, [*base, coder], down, down, down, [*base, tester]]
        code, streams = self.run_watch(["--fleet", "alpha", "--lease-minutes", "2", "--poll-seconds", "20"])
        self.assertEqual(code, 0)
        self.assertEqual([e.split(" ", 1)[1] for e in self.fleet.events()], [
            "seat-new coder in w1: watch add under captain",
            "seat-new tester in w1: watch add under captain",
            "seat-gone coder: watch remove under captain"])
        notes = streams.out.getvalue()
        self.assertEqual(notes.count("seat-watch: herdr listing unavailable; keeping the last known seats"), 2)
        self.assertEqual(notes.count("seat-watch: herdr listing is back"), 2)
        self.assertEqual(self.fleet.clock, 1_800_000_000.0 + 120)

    def test_missing_fleet_and_policy(self) -> None:
        streams = self.fleet.io()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            seat_watch.main([], streams)
        self.assertEqual(stop.exception.code, 1)
        self.fleet.env["FLEET_MONITOR_FLEET"] = "beta"
        self.assertEqual(seat_watch.main([], streams), 1)
        self.assertIn("no policy", streams.err.getvalue())

    def test_second_watcher_exits_3_without_watching(self) -> None:
        """R-FLEET-032: a watcher started while another holds the fleet's lock logs nothing and says why."""
        self.fleet.listings = [[agent("w1:p1", "captain"), agent("w1:p2", "coder")]]
        lock = self.fleet.base / "st" / "fleet-monitor" / "alpha" / "seat-watch"
        lock.parent.mkdir(parents=True)
        with lib("lockfile").locked_file.locked(lock, timeout=0):
            code, streams = self.run_watch()
        self.assertEqual(code, 3)
        self.assertIn("Error: another seat-watch already watches fleet alpha; this one exits without watching",
                      streams.err.getvalue())
        self.assertEqual(self.fleet.events(), [])
        self.assertEqual(self.fleet.watch(), {})
        self.assertEqual(self.run_watch()[0], 0)
        self.assertNotEqual(self.fleet.events(), [])

    def test_a_lease_under_one_minute_is_a_usage_error(self) -> None:
        with self.assertRaises(SystemExit), unittest.mock.patch("sys.stderr", io.StringIO()):
            seat_watch.main(["--lease-minutes", "0"], self.fleet.io())


def event(kind: str, **data: str) -> dict:
    """Return a herdr event envelope as the socket sends it."""
    return {"event": kind, "data": {"type": kind, **data}}


class SeatEventTests(unittest.TestCase):
    """seat-watch fed by a scripted herdr event stream (R-FLEET-032)."""

    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.fleet = Fleet(temp)
        self.base = [agent("w1:p1", "captain")]
        self.fleet.listings = [self.base]

    def listing(self, *agents: dict):
        """Return a script step that makes herdr list the base seats plus agents."""
        return lambda: setattr(self.fleet, "listings", [[*self.base, *agents]])

    def run_watch(self, *extra: str) -> seat_watch.Io:
        streams = self.fleet.io()
        self.assertEqual(seat_watch.main(["--fleet", "alpha", "--lease-minutes", "1", *extra], streams), 0)
        return streams

    def lines(self) -> list[str]:
        return [entry.split(" ", 1)[1] for entry in self.fleet.events()]

    def test_events_log_new_and_gone(self) -> None:
        coder = agent("w1:p2", "coder")
        self.fleet.streams = [[self.listing(coder), event("pane_created", pane_id="w1:p2", workspace_id="w1"),
                               self.listing(), event("pane_closed", pane_id="w1:p2", workspace_id="w1"), None]]
        self.run_watch()
        self.assertEqual(self.lines(), ["seat-new coder in w1: watch add under captain",
                                        "seat-gone coder: watch remove under captain; reason closed"])
        self.assertEqual(self.fleet.watch(), {})

    def test_exited_is_distinct_from_closed(self) -> None:
        pair = [agent("w1:p2", "coder"), agent("w1:p3", "tester"), agent("w2:p1", "stray")]
        self.fleet.listings = [[*self.base, *pair]]
        self.fleet.streams = [[event("pane_exited", pane_id="w1:p2", workspace_id="w1"),
                               event("pane_closed", pane_id="w1:p2", workspace_id="w1"),
                               event("pane_closed", pane_id="w1:p3", workspace_id="w1"),
                               event("workspace_closed", workspace_id="w2"), self.listing(), None]]
        self.run_watch()
        self.assertEqual(self.lines()[2:], ["seat-gone coder: watch remove under captain; reason exited",
                                            "seat-gone tester: watch remove under captain; reason closed",
                                            "seat-gone stray: watch remove under no captain; reason closed"])

    def test_seat_that_opens_and_closes_between_polls_is_logged(self) -> None:
        coder = agent("w1:p2", "coder")
        self.fleet.streams = [[self.listing(coder), event("pane_agent_detected", pane_id="w1:p2", workspace_id="w1"),
                               self.listing(), event("pane_exited", pane_id="w1:p2", workspace_id="w1"), None]]
        self.run_watch("--reconcile-seconds", "30")
        self.assertEqual(self.lines(), ["seat-new coder in w1: watch add under captain",
                                        "seat-gone coder: watch remove under captain; reason exited"])
        self.assertEqual(self.fleet.clock, 1_800_000_000.0 + 60)

    def test_stream_drop_falls_back_to_polling_then_resubscribes(self) -> None:
        coder, tester = agent("w1:p2", "coder"), agent("w1:p3", "tester")
        self.fleet.streams = [[None], herdr_mod.HerdrUnavailable("herdr restarting"),
                              [self.listing(coder, tester), event("pane_created", pane_id="w1:p3", workspace_id="w1"),
                               None]]
        self.fleet.listings = [self.base, self.base, [*self.base, coder]]
        streams = self.run_watch("--reconcile-seconds", "20", "--poll-seconds", "10")
        notes = streams.out.getvalue()
        self.assertIn("seat-watch: event stream dropped (herdr closed the event stream)", notes)
        self.assertIn("seat-watch: polling every 10 s; retrying events in 10 s (herdr restarting)", notes)
        self.assertIn("seat-watch: resubscribed to herdr events", notes)
        self.assertEqual(self.lines(), ["seat-new coder in w1: watch add under captain",
                                        "seat-new tester in w1: watch add under captain"])

    def test_event_stream_errors_from_the_herdr_client_mean_polling(self) -> None:
        stream_error = seat_watch.herdr_events.EventStreamError
        self.fleet.streams = [stream_error("cannot subscribe"), [None]]
        streams = self.run_watch("--poll-seconds", "10")
        self.assertIn("retrying events in 10 s (cannot subscribe)", streams.out.getvalue())
        self.assertIn("seat-watch: resubscribed to herdr events", streams.out.getvalue())

    def test_agent_killed_with_its_shell_is_gone_once_as_released(self) -> None:
        coder = agent("w1:p2", "coder")
        self.fleet.listings = [[*self.base, coder]]
        detected = {"agent": "claude", "pane_id": "w1:p2", "workspace_id": "w1"}
        released = {**detected, "final_status": "idle", "released": True}
        self.fleet.streams = [[event("pane_agent_detected", **detected), event("pane_agent_detected", **released),
                               event("pane_agent_detected", **released),
                               event("pane_exited", pane_id="w1:p2", workspace_id="w1"), self.listing(), None]]
        self.run_watch()
        self.assertEqual(self.lines(), [
            "seat-new coder in w1: watch add under captain",
            "seat-gone coder: watch remove under captain; reason released (final status idle)"])

    def test_released_agent_in_a_live_pane_is_gone_before_herdr_drops_it(self) -> None:
        coder = agent("w1:p2", "coder")
        self.fleet.listings = [[*self.base, coder]]
        self.fleet.streams = [[event("pane_agent_detected", pane_id="w1:p2", workspace_id="w1", released=True),
                               event("pane_created", pane_id="w1:p9", workspace_id="w1"), None, self.listing(), None]]
        self.run_watch("--reconcile-seconds", "10")
        self.assertEqual(self.lines(), ["seat-new coder in w1: watch add under captain",
                                        "seat-gone coder: watch remove under captain; reason released"])
        self.assertEqual(self.fleet.events()[1].split(" ", 1)[0], eventlog.stamp(1_800_000_000.0))

    def test_reconcile_catches_a_missed_event_without_a_duplicate(self) -> None:
        coder = agent("w1:p2", "coder")
        self.fleet.streams = [[self.listing(coder), None, None,
                               event("pane_created", pane_id="w1:p2", workspace_id="w1"), None]]
        self.run_watch("--reconcile-seconds", "20")
        self.assertEqual(self.fleet.events(), [f"{eventlog.stamp(1_800_000_000.0 + 20)} seat-new coder in w1: "
                                               "watch add under captain"])


class EventLogTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.path = temp / "log" / "event_log.yaml"

    def test_append_quotes_and_round_trips(self) -> None:
        tricky = 'dispatched "x": a\\b # not a comment'
        line = eventlog.append(self.path, tricky, 0, eventlog.Limits())
        self.assertEqual(line, '- "1970-01-01T00:00:00Z dispatched \\"x\\": a\\\\b # not a comment"')
        eventlog.append(self.path, "second", 60, eventlog.Limits())
        self.assertEqual(yamlio.plain(yamlio.load_yaml(self.path)),
                         [f"1970-01-01T00:00:00Z {tricky}", "1970-01-01T00:01:00Z second"])

    def test_rejects_multiline_and_empty_events(self) -> None:
        for text in ("a\nb", "  ", "a\rb", "a\x1b[2Jb", "a\x00b", "a\u2028b", "a\x85b"):
            with self.subTest(text=text), self.assertRaises(errors.FleetError):
                eventlog.append(self.path, text, 0, eventlog.Limits())
        self.assertFalse(self.path.exists())

    def test_rotation_keeps_backups_keep_files(self) -> None:
        bounds = eventlog.Limits(max_entries=2, keep=1)
        for second in range(5):
            eventlog.append(self.path, f"e{second}", second * 3600, bounds)
        rotated = sorted(self.path.parent.glob("event_log.yaml.bak-*-rotate"))
        self.assertEqual(len(rotated), 1)
        self.assertEqual(len(yamlio.plain(yamlio.load_yaml(self.path))), 1)

    def test_invalid_existing_log_is_refused(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text("a: 1\n", encoding="utf-8")
        with self.assertRaises(errors.FleetError):
            eventlog.append(self.path, "x", 0, eventlog.Limits())

    def test_failed_validation_restores_the_previous_content(self) -> None:
        eventlog.append(self.path, "kept", 0, eventlog.Limits())
        before = self.path.read_text(encoding="utf-8")
        real = eventlog.entries
        calls = []

        def flaky(text: str) -> list[str]:
            calls.append(text)
            if len(calls) == 2:
                raise errors.FleetError("bad parse")
            return real(text)

        with unittest.mock.patch.object(eventlog, "entries", side_effect=flaky):
            with self.assertRaises(errors.FleetError):
                eventlog.append(self.path, "lost", 1, eventlog.Limits())
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_unterminated_file_gets_a_newline(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text('- "old"', encoding="utf-8")
        eventlog.append(self.path, "new", 0, eventlog.Limits())
        self.assertEqual(yamlio.plain(yamlio.load_yaml(self.path)), ["old", "1970-01-01T00:00:00Z new"])

    def test_limits_from_policy(self) -> None:
        self.assertEqual(eventlog.limits(None), eventlog.Limits(2000, 10))
        policy = {"quartermaster": {"event_log": {"max_entries": 5}}, "backups": {"keep": 2}}
        self.assertEqual(eventlog.limits(policy), eventlog.Limits(5, 2))


class EventLogCliTests(unittest.TestCase):
    def test_append_with_and_without_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fleet = Fleet(Path(tmp))
            out, err = io.StringIO(), io.StringIO()
            cli_io = event_log_cli.Io(env=fleet.env, home=Path(tmp), now=lambda: 0.0, out=out, err=err)
            self.assertEqual(event_log_cli.main(["append", "--fleet", "alpha", "landed t1"], cli_io), 0)
            self.assertEqual(out.getvalue(), '"1970-01-01T00:00:00Z landed t1"\n')
            self.assertEqual(fleet.events(), ["1970-01-01T00:00:00Z landed t1"])
            fleet.env["FLEET_MONITOR_FLEET"] = "beta"
            self.assertEqual(event_log_cli.main(["append", "no policy needed"], cli_io), 0)
            self.assertEqual(event_log_cli.main(["append", "--fleet", "Bad", "x"], cli_io), 1)
            self.assertIn("Error:", err.getvalue())
            self.assertIn("Note: defaulted --fleet to beta", err.getvalue())
            del fleet.env["FLEET_MONITOR_FLEET"]
            with contextlib.redirect_stderr(io.StringIO()) as usage, self.assertRaises(SystemExit) as stop:
                event_log_cli.main(["append", "x"], cli_io)
            self.assertEqual(stop.exception.code, 1)
            self.assertIn("Example: event_log.py append x --fleet <FLEET>", usage.getvalue())

    def test_line_breaks_are_folded_and_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fleet = Fleet(Path(tmp))
            folded = 'folded line breaks in TEXT into " / "'
            for given, notes in (("a\n\n b\r\nc\n", [folded]), ("a\\nb", ["read \\n in TEXT as a line break", folded])):
                with self.subTest(given=given):
                    err = io.StringIO()
                    cli_io = event_log_cli.Io(env=fleet.env, home=Path(tmp), now=lambda: 0.0, out=io.StringIO(),
                                              err=err)
                    self.assertEqual(event_log_cli.main(["append", "--fleet", "alpha", given], cli_io), 0)
                    self.assertEqual(err.getvalue(), "".join(f"Note: {note}\n" for note in notes))
            self.assertEqual(fleet.events(), ["1970-01-01T00:00:00Z a / b / c", "1970-01-01T00:00:00Z a / b"])

    def test_empty_or_non_printable_text_is_still_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fleet = Fleet(Path(tmp))
            for given, refusal in (("\n\n", "Error: an event must be one non-empty line"),
                                   ("a\x1b[0mb", "Error: TEXT holds a control or non-printable character U+001B")):
                with self.subTest(given=given):
                    err = io.StringIO()
                    cli_io = event_log_cli.Io(env=fleet.env, home=Path(tmp), now=lambda: 0.0, out=io.StringIO(),
                                              err=err)
                    self.assertEqual(event_log_cli.main(["append", "--fleet", "alpha", given], cli_io), 1)
                    self.assertIn(refusal, err.getvalue())


class EntryPointTests(unittest.TestCase):
    def test_scripts_run_as_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"HOME": tmp, "XDG_CONFIG_HOME": tmp, "XDG_STATE_HOME": tmp}
            code, _, err = run_script("seat_watch.py", ["--fleet", "alpha"], env, Path(tmp))
            self.assertEqual(code, 1)
            self.assertIn("Error: no policy", err)
            code, out, _ = run_script("event_log.py", ["append", "--fleet", "alpha", "hello"], env, Path(tmp))
            self.assertEqual(code, 0)
            self.assertIn("hello", out)
            for name in ("seat_watch", "event_log"):
                self.assertTrue(hasattr(script(name), "__doc__"))


class EphemeralSeatWatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.fleet = Fleet(temp)

    def test_ephemeral_is_never_added_to_hang_watch_or_event_records(self) -> None:
        self.fleet.listings = [[agent("w1:p1", "captain"), agent("w1:p2", "pi-unit1")]]
        code = seat_watch.main(
            ["--fleet", "alpha", "--lease-minutes", "1", "--poll-seconds", "20"], self.fleet.io())
        self.assertEqual(code, 0)
        self.assertEqual(self.fleet.watch(), {})
        self.assertEqual(self.fleet.events(), [])


if __name__ == "__main__":
    unittest.main()
