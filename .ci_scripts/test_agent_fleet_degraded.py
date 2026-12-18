#!/usr/bin/env python3
"""Tests for degraded-state logging: one DEGRADED and one RECOVERED event-log line per state, and wake warnings."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import RULE, agent, lib
from test_agent_fleet_daemon import DaemonCase
from test_agent_fleet_seat_watch import Fleet

degraded = lib("degraded")
eventlog = lib("eventlog")
herdr_mod = lib("herdr")
seat_watch = lib("seat_watch")
yamlio = lib("yamlio")


def event_texts(path: Path) -> list[str]:
    """Return the event-log lines without their timestamps."""
    lines = yamlio.plain(yamlio.load_yaml(path)) if path.is_file() else []
    return [line.split(" ", 1)[1] for line in lines]


class DegradedStatesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "event_log.yaml"
        self.clock = 1_800_000_000.0

    def states(self) -> degraded.DegradedStates:
        return degraded.DegradedStates(self.path, self.write)

    def write(self, text: str) -> None:
        eventlog.append(self.path, text, self.clock, eventlog.Limits())

    def test_each_state_is_written_once_when_it_starts_and_once_when_it_ends(self) -> None:
        states = self.states()
        states.enter("tool", "thing down", "first\nreason\x1b")
        states.enter("tool", "thing down", "second reason")
        states.leave("tool", "thing down")
        states.leave("tool", "thing down")
        self.assertEqual(event_texts(self.path), ["DEGRADED tool: thing down; first reason",
                                                  "RECOVERED tool: thing down"])

    def test_another_instance_sees_the_state_from_the_event_log(self) -> None:
        self.states().enter("seat-watch", "herdr listing unavailable")
        later = self.states()
        later.enter("seat-watch", "herdr listing unavailable", "again")
        self.assertEqual(later.warnings(), ["degraded: seat-watch: herdr listing unavailable"])
        self.assertEqual(degraded.active_states(self.path), {"seat-watch: herdr listing unavailable": ""})
        later.leave("seat-watch", "herdr listing unavailable")
        self.assertEqual(self.states().warnings(), [])
        self.assertEqual(len(event_texts(self.path)), 2)

    def test_a_state_still_active_after_rotation_is_written_again(self) -> None:
        states = self.states()
        states.enter("tool", "thing down", "first")
        self.path.replace(self.path.with_name("event_log.yaml.bak-rotated"))
        self.assertEqual(states.warnings(), [])
        states.enter("tool", "thing down", "still")
        self.assertEqual(event_texts(self.path), ["DEGRADED tool: thing down; still"])
        self.assertEqual(states.warnings(), ["degraded: tool: thing down"])

    def test_unreadable_log_is_a_fleet_error(self) -> None:
        for text in ("a: 1\n", "- [unclosed\n"):
            self.path.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(lib("errors").FleetError):
                degraded.active_states(self.path)
        with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaisesRegex(lib("errors").FleetError, "Permission denied"):
                degraded.active_states(self.path)

    def test_record_change_returns_why_the_event_log_did_not_take_a_change(self) -> None:
        self.assertEqual(degraded.record_change(self.states().enter, "tool", "thing down", "why"), "")
        self.assertEqual(event_texts(self.path), ["DEGRADED tool: thing down; why"])

        def broken(*_args: str) -> None:
            raise lib("errors").FleetError("disk full")
        self.assertEqual(degraded.record_change(broken, "tool", "thing down"),
                         "degraded state not recorded in the event log: disk full")


class DaemonDegradedTests(DaemonCase):
    def events(self) -> list[str]:
        return [text for text in event_texts(self.state / "event_log.yaml")
                if text.startswith(("DEGRADED ", "RECOVERED "))]

    def test_herdr_backoff_is_logged_once_when_it_starts_and_once_when_it_ends(self) -> None:
        self.world.herdr_down = True
        self.run_ticks(3)
        self.assertEqual(self.events(), ["DEGRADED fleet-monitor: herdr unreachable, backing off; connection refused"])
        self.assertEqual(len([e for e in self.log() if e["skip_reason"].startswith("herdr-unreachable")]), 3)
        self.world.herdr_down = False
        self.run_ticks(2)
        self.assertEqual(self.events()[1:], ["RECOVERED fleet-monitor: herdr unreachable, backing off"])

    def test_fleet_decision_log_init_failure_is_logged_once_until_it_succeeds(self) -> None:
        self.world.proc_codes.update(init=1, add=1)
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        self.run_ticks(4)
        self.assertEqual([call[2] for call in self.world.calls].count("init"), 3)
        self.assertEqual(self.events(),
                         ["DEGRADED fleet-monitor: fleet decision log init failed for captain captain; exit 1"])
        self.world.proc_codes["init"] = 0
        self.run_ticks()
        self.assertEqual(self.events()[1:],
                         ["RECOVERED fleet-monitor: fleet decision log init failed for captain captain"])

    def test_active_states_are_warnings_in_the_next_wake_file(self) -> None:
        log = self.state / "event_log.yaml"
        eventlog.append(log, "DEGRADED seat-watch: herdr listing unavailable; refused", self.world.clock,
                        eventlog.Limits())
        self.run_ticks()
        body = self.wake_text()
        self.assertIn("  | degraded: seat-watch: herdr listing unavailable", body.split("Warnings:\n", 1)[1])

    def test_unreadable_event_log_is_a_wake_warning_not_a_stop(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "event_log.yaml").write_text("a: 1\n", encoding="utf-8")
        code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        self.assertEqual(self.last()["decision"], "wake")
        self.assertTrue(any(w.startswith("degraded states unreadable") for w in self.last()["warnings"]))

    def test_corrupt_event_log_never_stops_the_stuck_input_card(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "event_log.yaml").write_text("a: 1\n", encoding="utf-8")
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        code, _ = self.run_ticks(2)
        self.assertEqual(code, 0)
        self.assertIn("add", [call[2] for call in self.world.calls])
        reasons = [e.get("skip_reason", "") for e in self.log()]
        self.assertTrue(any(r.startswith("degraded state not recorded") for r in reasons))
        self.assertIn("decision-log-init: created", str(reasons))

    def test_unwritable_event_log_is_an_error_entry(self) -> None:
        (self.state / "event_log.yaml").mkdir(parents=True)
        self.world.herdr_down = True
        code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        self.assertIn("degraded state not recorded", self.log()[0]["skip_reason"])


class SeatWatchDegradedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fleet = Fleet(Path(self.tmp.name))

    def run_watch(self) -> str:
        streams = self.fleet.io()
        argv = ["--fleet", "alpha", "--lease-minutes", "2", "--poll-seconds", "20"]
        self.assertEqual(seat_watch.main(argv, streams), 0)
        return streams.out.getvalue()

    def test_lost_listing_and_lost_events_are_logged_once_each_way(self) -> None:
        down = herdr_mod.HerdrUnavailable("server_not_running")
        base = [agent("w1:p1", "captain")]
        self.fleet.listings = [down, down, down, base]
        self.fleet.streams = [down, down, [None, None, None]]
        notes = self.run_watch()
        self.assertEqual([e for e in event_texts(self.fleet.log) if "DEGRADED" in e or "RECOVERED" in e], [
            "DEGRADED seat-watch: herdr listing unavailable; server_not_running",
            "DEGRADED seat-watch: herdr events unavailable, polling the listing; server_not_running",
            "RECOVERED seat-watch: herdr listing unavailable",
            "RECOVERED seat-watch: herdr events unavailable, polling the listing"])
        self.assertIn("seat-watch: herdr listing unavailable; keeping the last known seats", notes)
        self.assertIn("seat-watch: resubscribed to herdr events", notes)


if __name__ == "__main__":
    unittest.main()
