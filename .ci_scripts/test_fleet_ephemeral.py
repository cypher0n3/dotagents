#!/usr/bin/env python3
"""Ephemeral agents are watched live without durable seat records."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import agent, lib
from test_agent_fleet_daemon import DaemonCase
import test_agent_fleet_seat_watch as seat_support


class EphemeralMonitorTests(DaemonCase):
    def test_ephemeral_is_watched_but_not_saved_in_state(self) -> None:
        self.world.agents.append(agent("w1:p3", "pi-unit1", status="working"))
        self.world.tails["w1:p3"] = "same output\n"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("pi-unit1", daemon.state["captains"]["captain"]["agents"])
        saved = lib("yamlio").load_mapping(daemon.state_path)
        self.assertNotIn("pi-unit1", saved["captains"]["captain"]["agents"])
        self.assertNotIn("pi-unit1", (self.root / "agents" / "fleet-config.yaml").read_text())
        self.assertFalse((self.root / "agents" / "pi-unit1").exists())
        self.world.advance(1800)
        daemon.tick()
        self.assertIn("stall-likely:pi-unit1", self.last().get("reasons", []))
        saved = lib("yamlio").load_mapping(daemon.state_path)
        self.assertNotIn("pi-unit1", saved["captains"]["captain"]["agents"])


class EphemeralSeatWatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fleet = seat_support.Fleet(Path(temporary.name))

    def test_ephemeral_is_never_added_to_hang_watch_or_event_records(self) -> None:
        self.fleet.listings = [[agent("w1:p1", "captain"), agent("w1:p2", "pi-unit1")]]
        code = seat_support.seat_watch.main(
            ["--fleet", "alpha", "--lease-minutes", "1", "--poll-seconds", "20"], self.fleet.io())
        self.assertEqual(code, 0)
        self.assertEqual(self.fleet.watch(), {})
        self.assertEqual(self.fleet.events(), [])


if __name__ == "__main__":
    unittest.main()
