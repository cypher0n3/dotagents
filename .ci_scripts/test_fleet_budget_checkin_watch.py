"""Fleet Budget: Check-In uses live watch samples and the shared delivery book."""

from datetime import timedelta
import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_budget_test_support import WatchCase, yamlio

meter = lib("meter")


class CheckinWatchTests(WatchCase):
    def report(self):
        with mock.patch.object(meter, "read", side_effect=AssertionError("check-in ran a meter")):
            code, out, err = self.command("check-in")
        self.assertEqual(code, 0, err)
        return yamlio.yaml_lite.loads(out)["pools"][0]

    def test_unchanged_watch_sample_keeps_checkin_fresh(self):
        self.assertEqual(self.tick()[0], 0)
        for _ in range(12):
            self.advance(40)
            self.assertEqual(self.tick()[0], 0)
        result = self.report()
        self.assertEqual((result["status"], result["age_seconds"], result["used"]), ("ok", 0, 40))
        self.now += timedelta(seconds=1801)
        code, out, _ = self.command("check-in")
        self.assertEqual(code, 3)
        self.assertEqual(yamlio.yaml_lite.loads(out)["pools"][0]["status"], "stale")

    def test_watch_sample_remains_readable_without_meter_log(self):
        self.assertEqual(self.tick()[0], 0)
        self.log.unlink()
        result = self.report()
        self.assertEqual((result["status"], result["used"], result["age_seconds"]), ("ok", 40, 0))
        self.assertEqual(result["window"]["start"], meter.fmt(self.start))
        self.assertEqual(result["window"]["resets_at"], meter.fmt(self.reset))

    def test_blocked_then_completed_stop_and_changed_line(self):
        self.assertEqual(self.tick()[0], 0)
        self.advance(55)
        self.outcomes["worker"] = 10
        self.assertEqual(self.tick()[0], 0)
        self.assertIn("stop_pending", self.report()["flags"])
        self.outcomes["worker"] = 0
        self.assertEqual(self.tick()[0], 0)
        self.assertNotIn("stop_pending", self.report()["flags"])
        self.add_record("day-target", "54")
        self.assertIn("stop_pending", self.report()["flags"])
        self.assertEqual(self.tick()[0], 0)
        self.assertNotIn("stop_pending", self.report()["flags"])

    def test_drift_baseline_agrees_with_watch_stop_line(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(window_hours=28))
        self.now = (self.now + timedelta(days=1)).replace(hour=0)
        self.start = self.now - timedelta(hours=2)
        self.reset = self.now + timedelta(hours=26)
        self.used = 10
        self.assertEqual(self.tick()[0], 0)
        self.now += timedelta(hours=1)
        self.used = 95
        self.start = self.now.replace(hour=0)
        self.reset = self.now.replace(hour=20) + timedelta(days=1)
        self.assertEqual(self.tick()[0], 0)
        result = self.report()
        self.assertAlmostEqual(result["day_target"], 10 + 90 * 24 / 26)
        self.assertNotIn("stop_pending", result["flags"])
        self.assertIn("worker", self.names())

    def test_carried_marker_is_a_completed_stop(self):
        self.used = 55
        self.assertEqual(self.tick()[0], 0)
        self.assertNotIn("stop_pending", self.report()["flags"])
        self.assertEqual(self.names(), [])

    def test_newer_log_reading_wins_over_sample(self):
        self.assertEqual(self.tick()[0], 0)
        self.now += timedelta(minutes=5)
        reading = meter.Reading(self.now, 45, self.start, self.reset)
        event = meter.fmt(self.now) + " " + meter.meter_text("pro", reading)
        self.log.write_text(yamlio.dump_yaml([*self.events(), event]), encoding="utf-8")
        result = self.report()
        self.assertEqual((result["used"], result["age_seconds"]), (45, 0))

    def test_completed_marker_must_match_day_window_and_scope(self):
        self.assertEqual(self.tick()[0], 0)
        self.advance(55)
        self.assertEqual(self.tick()[0], 0)
        original = yamlio.load_yaml(self.state_path)
        for field, value in (("day", "2026-12-11"), ("window", "prior-window"), ("scope", "other")):
            with self.subTest(field=field):
                state = yamlio.yaml_lite.loads(yamlio.dump_yaml(original))
                for entry in state["pools"]["pro"]["book"].values():
                    if entry["kind"] == "STOP":
                        entry[field] = value
                self.state_path.write_text(yamlio.dump_yaml(state), encoding="utf-8")
                self.assertIn("stop_pending", self.report()["flags"])

    def test_scoped_rule_needs_its_own_completed_stop(self):
        self.assertEqual(self.tick()[0], 0)
        self.advance(55)
        self.assertEqual(self.tick()[0], 0)
        self.assertEqual(self.command("add", "day-target", "pro", "50", "--scope-fleet", "alpha")[0], 0)
        self.assertIn("stop_pending", self.report()["flags"])
        self.assertEqual(self.tick()[0], 0)
        self.assertNotIn("stop_pending", self.report()["flags"])

    def test_unreadable_watch_tick_does_not_reuse_healthy_status(self):
        self.assertEqual(self.tick()[0], 0)
        self.now += timedelta(minutes=5)
        self.reading_error = "offline"
        self.assertEqual(self.tick()[0], 3)
        code, out, _ = self.command("check-in")
        result = yamlio.yaml_lite.loads(out)["pools"][0]
        self.assertEqual((code, result["status"], result["used"], result["age_seconds"]),
                         (3, "unknown", 40, 300))


if __name__ == "__main__":
    unittest.main()
