#!/usr/bin/env python3
"""Watchers wait by design; on-call absence is normal."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import agent, lib
from test_agent_fleet_daemon import DaemonCase

yamlio = lib("yamlio")


class WatcherLifetimeTests(DaemonCase):
    def configure_scout(self, lifetime: str = "persistent") -> None:
        path = self.root / "agents" / "fleet-config.yaml"
        document = yamlio.load_mapping(path)
        document["agents"]["Scout"] = {"purpose": "Watches events.", "kind": "pi", "role": "watcher",
                                       "lifetime": lifetime}
        path.write_text(yamlio.dump_yaml(document), encoding="utf-8")
        self.board([])

    def test_waiting_watcher_is_not_flagged_for_an_unchanged_screen(self) -> None:
        self.configure_scout()
        self.world.agents.append(agent("w1:p3", "scout", status="working"))
        self.world.tails["w1:p3"] = "waiting for events\n"
        daemon = self.live_daemon()
        daemon.tick()
        self.world.advance(1800)
        daemon.tick()
        self.assertNotIn("stall-likely:scout", self.last().get("reasons", []))

    def test_persistent_watcher_missing_pane_is_reported(self) -> None:
        self.configure_scout()
        daemon = self.live_daemon()
        daemon.tick()
        self.assertTrue(any("watch-miss: Scout" in warning for warning in self.last().get("warnings", [])))

    def test_on_call_absence_is_not_reported_even_on_a_watch_list(self) -> None:
        self.configure_scout("on-call")
        (self.config / "hang_watch.yaml").write_text("lead: [Scout]\n", encoding="utf-8")
        daemon = self.live_daemon()
        daemon.tick()
        self.assertFalse(any("watch-miss: Scout" in warning for warning in self.last().get("warnings", [])))

    def test_watcher_stopped_mid_task_is_reported(self) -> None:
        self.configure_scout()
        self.world.agents.append(agent("w1:p3", "scout", status="done"))
        self.board([{"id": "watch-task", "title": "Relay an event", "status": "in_progress",
                     "assignee": {"kind": "agent", "name": "Scout"}}])
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("blocked:scout", self.last().get("reasons", []))


if __name__ == "__main__":
    unittest.main()
