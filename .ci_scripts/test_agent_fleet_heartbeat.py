#!/usr/bin/env python3
"""Tests for the daemon heartbeat, the stale-heartbeat warning, and `leader-wake status` (R-FLEET-060)."""

from __future__ import annotations

import io
import unittest

from agent_fleet_test_support import lib
from test_agent_fleet_daemon import DaemonCase

heartbeat = lib("heartbeat")
leader_wake = lib("leader_wake")
yamlio = lib("yamlio")
wakefile = lib("wakefile")


class HeartbeatUnitTests(unittest.TestCase):
    def test_age_of_absent_or_unreadable_heartbeat_is_none(self) -> None:
        for state in ({}, {"heartbeat": 5}, {"heartbeat": "yesterday"}, None):
            self.assertIsNone(heartbeat.age_seconds(state, 100.0), state)

    def test_stale_boundary_is_two_ticks(self) -> None:
        now = 1_800_000_000.0
        self.assertFalse(heartbeat.is_stale({"heartbeat": wakefile.utc_iso(now - 1200)}, now, 600))
        self.assertTrue(heartbeat.is_stale({"heartbeat": wakefile.utc_iso(now - 1201)}, now, 600))
        self.assertTrue(heartbeat.is_stale({}, now, 600))

    def test_planned_backoff_sleep_extends_the_boundary(self) -> None:
        now = 1_800_000_000.0

        def state(age: float, sleep: float) -> dict:
            return {"heartbeat": wakefile.utc_iso(now - age), "next_tick_due": wakefile.utc_iso(now - age + sleep)}

        self.assertFalse(heartbeat.is_stale(state(32, 40), now, 10))
        self.assertFalse(heartbeat.is_stale(state(50, 40), now, 10))
        self.assertTrue(heartbeat.is_stale(state(51, 40), now, 10))
        self.assertTrue(heartbeat.is_stale(state(21, 5), now, 10))
        self.assertEqual(heartbeat.stale_warning(state(32, 40), now, 10), "")

    def test_planned_sleep_is_capped(self) -> None:
        now = 1_800_000_000.0
        cap = heartbeat.MAX_SLEEP_SECONDS
        far = {"heartbeat": wakefile.utc_iso(now - cap - 11), "next_tick_due": wakefile.utc_iso(now + 10**8)}
        self.assertTrue(heartbeat.is_stale(far, now, 10))
        far["heartbeat"] = wakefile.utc_iso(now - cap - 10)
        self.assertFalse(heartbeat.is_stale(far, now, 10))

    def test_warning_only_for_an_old_recorded_heartbeat(self) -> None:
        now = 1_800_000_000.0
        state = {"heartbeat": wakefile.utc_iso(now - 1500)}
        self.assertEqual(heartbeat.stale_warning(state, now, 600), "heartbeat-stale: 1500")
        self.assertEqual(heartbeat.stale_warning(state, now, 1000), "")
        self.assertEqual(heartbeat.stale_warning({}, now, 600), "")


class DaemonHeartbeatTests(DaemonCase):
    def state_yaml(self) -> dict:
        return yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))

    def status(self) -> tuple[int, dict, str]:
        streams = self.io()
        streams.out = io.StringIO()
        code = leader_wake.main(["status", "--fleet", "alpha"], streams)
        text = streams.out.getvalue()
        return code, (yamlio.plain(yamlio.yaml_lite.loads(text)) if text else {}), streams.err.getvalue()

    def test_completed_tick_records_heartbeat(self) -> None:
        start = self.world.clock
        self.run_ticks()
        self.assertEqual(self.state_yaml()["heartbeat"], wakefile.utc_iso(start))

    def test_herdr_unreachable_skip_tick_still_writes_heartbeat(self) -> None:
        self.world.herdr_down = True
        start = self.world.clock
        self.run_ticks()
        self.assertEqual(self.state_yaml()["heartbeat"], wakefile.utc_iso(start))
        self.assertTrue(self.log()[-1]["skip_reason"].startswith("herdr-unreachable"))

    def test_herdr_backoff_records_the_planned_wake(self) -> None:
        self.world.herdr_down = True
        start = self.world.clock
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.state_yaml()["next_tick_due"], wakefile.utc_iso(start + daemon.backoff))
        self.world.advance(daemon.backoff)
        daemon.tick()
        self.assertEqual(self.state_yaml()["next_tick_due"], wakefile.utc_iso(self.world.clock + daemon.backoff))
        self.assertEqual(daemon.backoff, 2 * self.policy["tick_seconds"])
        self.world.advance(daemon.backoff - 1)
        code, report, _ = self.status()
        self.assertEqual((code, report["stale"]), (0, False))
        self.assertNotIn("heartbeat-stale", str(self.log()[-1]))

    def test_tick_stopped_mid_run_writes_no_heartbeat(self) -> None:
        daemon = self.live_daemon()
        real = daemon._lead_entries

        def stop_after_lead(lead, agents):
            entries = real(lead, agents)
            daemon.deps.stop.request("SIGTERM")
            return entries

        daemon._lead_entries = stop_after_lead
        daemon.tick()
        self.assertTrue((self.state / "state.yaml").is_file())
        self.assertNotIn("heartbeat", self.state_yaml())

    def test_status_fresh_then_stale(self) -> None:
        self.run_ticks()
        self.world.clock -= self.policy["tick_seconds"]
        code, report, _ = self.status()
        self.assertEqual(code, 0)
        self.assertEqual(report["stale"], False)
        self.assertEqual(report["age_seconds"], 0)
        self.assertEqual(report["tick_seconds"], self.policy["tick_seconds"])
        self.world.advance(2 * self.policy["tick_seconds"] + 1)
        code, report, _ = self.status()
        self.assertEqual(code, 3)
        self.assertEqual(report["stale"], True)

    def test_status_without_state_is_stale(self) -> None:
        code, report, _ = self.status()
        self.assertEqual(code, 3)
        self.assertIsNone(report["heartbeat"])

    def test_status_with_unreadable_state_is_stale(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "state.yaml").write_text("heartbeat: [unclosed\n", encoding="utf-8")
        self.assertEqual(self.status()[0], 3)

    def test_status_on_a_bad_policy_exits_1(self) -> None:
        (self.config / "policy.yaml").unlink()
        code, _, err = self.status()
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)

    def test_status_on_a_malformed_fleet_exits_1(self) -> None:
        streams = self.io()
        code = leader_wake.main(["status", "--fleet", "../bad"], streams)
        self.assertEqual(code, 1)
        self.assertIn("Error:", streams.err.getvalue())

    def test_resumed_daemon_warns_in_entries_and_wake(self) -> None:
        self.run_ticks()
        gap = 3 * self.policy["tick_seconds"]
        self.world.advance(gap)
        for path in self.wake_files():
            path.unlink()
        start = self.world.clock
        self.run_ticks()
        warning = f"heartbeat-stale: {gap + self.policy['tick_seconds']}"
        tick_entries = [e for e in self.log() if e["time"] == wakefile.utc_iso(start)]
        self.assertTrue(tick_entries)
        for entry in tick_entries:
            self.assertIn(warning, entry.get("warnings", []))
        wakes = self.wake_files()
        self.assertTrue(wakes)
        text = wakes[-1].read_text(encoding="utf-8")
        self.assertIn("Warnings:", text)
        self.assertIn(warning, text)
        self.assertEqual(self.state_yaml()["heartbeat"], wakefile.utc_iso(start))

    def test_fresh_daemon_has_no_warning(self) -> None:
        self.run_ticks(ticks=2)
        self.assertFalse(any("heartbeat-stale" in str(e.get("warnings")) for e in self.log()))


if __name__ == "__main__":
    unittest.main()
