"""Fleet Budget: Check-In and Cost Hints pure reports without process or policy-file dependencies."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import time
import unittest
from unittest import mock

from agent_fleet_test_support import call_main, lib

checkin = lib("budget_checkin")
NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)


class ReportValueTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, {"TZ": "UTC"})
        patch.start()
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(patch.stop)

    def test_cost_hint_record_precedes_last_ten_burn_median(self):
        pool = {"name": "pro", "allowance": {"cheap_models": [
            {"model": "small", "effort": "low"}, {"model": "empty"}]}}
        entries = [f"2026-12-12T10:00:00Z BURN pro small low {value}" for value in range(20)]
        rows = checkin.hints(pool, [], entries, NOW)
        self.assertEqual(rows[0], {"model": "small", "effort": "low", "value": 14.5, "source": "learned"})
        self.assertEqual(rows[1], {"model": "empty", "effort": None, "value": None, "source": None})
        record = {"id": "hint", "pool": "pro", "kind": "cost-hint", "value": 2,
                  "scope": {"model": ["small"], "effort": "low"}}
        rows = checkin.hints(pool, [record], entries, NOW)
        self.assertEqual((rows[0]["value"], rows[0]["source"]), (2, "record"))
        record["until"] = "2026-12-12T11:00:00Z"
        self.assertEqual(checkin.hints(pool, [record], entries, NOW)[0]["source"], "learned")

    def test_bad_burns_do_not_estimate_and_carried_values_keep_time(self):
        pool = {"name": "pro", "allowance": {"cheap_models": [{"model": "small", "effort": "low"}]}}
        entries = [f"2026-12-12T10:00:00Z BURN pro small low {value}" for value in ("bad", "nan", "-1")]
        self.assertIsNone(checkin.hints(pool, [], entries, NOW)[0]["value"])
        entries += ["2026-12-12T10:00:00Z BURN pro small low 2 carried-from old"]
        self.assertEqual(checkin.hints(pool, [], entries, NOW)[0]["value"], 2)

    def test_today_alerts_include_recipients_and_delivery_outcomes(self):
        entries = ["2026-12-11T12:00:00Z STOP pro used=20 prompted=worker relays=boss",
                   "2026-12-12T10:00:00Z STOP pro used=30 prompted=worker relays=boss carried-from old",
                   "2026-12-12T10:00:01Z DELIVERY pro STOP worker blocked",
                   "2026-12-12T10:05:01Z DELIVERY pro STOP worker delivered",
                   "2026-12-12T11:00:00Z BUDGET-ADD target"]
        alerts = checkin.alerts_today(entries, NOW)
        self.assertEqual([row["kind"] for row in alerts], ["STOP", "DELIVERY", "DELIVERY"])
        self.assertIn("prompted=worker", alerts[0]["text"])
        self.assertEqual(alerts[0]["recipients"], ["worker"])
        self.assertEqual(alerts[1]["outcomes"], {"worker": "blocked"})
        self.assertEqual(alerts[2]["outcomes"], {"worker": "delivered"})
        self.assertNotIn("carried-from", alerts[0]["text"])
        self.assertTrue(alerts[-1]["text"].endswith("delivered"))

    def test_full_percent_snapshot(self):
        meter = lib("meter")
        pool = {"name": "pro", "meter": {"command": ["fake"]}}
        policy = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 15}}
        history = []
        for used, at in ((40, NOW.replace(hour=0)), (46, NOW - timedelta(hours=3)), (50, NOW)):
            row = meter.Reading(at, used, NOW - timedelta(days=2), NOW + timedelta(days=5))
            history.append(meter.fmt(at) + " " + meter.meter_text("pro", row))
        result = checkin.check_in(policy, [], history, NOW, fleet="alpha")
        report = result["pools"][0]
        self.assertEqual(report["status"], "ok")
        self.assertAlmostEqual(report["mark"], 40 + 60 / 11)
        self.assertAlmostEqual(report["day_target"], 40 + 120 / 11)
        self.assertEqual(report["pace"], "over")
        self.assertEqual(report["rate_per_hour"]["low"], 1)

    def test_rotation_copies_are_counted_once_in_time_order(self):
        pool = {"name": "pro"}
        old = "2026-12-12T09:00:00Z BURN pro small low 1"
        new = "2026-12-12T10:00:00Z BURN pro small low 9"
        rows = checkin.hints(pool, [], [old, new, old + " carried-from backup"], NOW)
        self.assertEqual(rows[0]["value"], 5)
        stop = "2026-12-12T10:00:00Z STOP pro prompted=worker relays=boss"
        self.assertEqual(len(checkin.alerts_today([stop, stop + " carried-from backup"], NOW)), 1)

    def test_unreadable_and_malformed_samples_keep_last_good_usage(self):
        pool = {"name": "pro", "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 15}}
        good = ("2026-12-12T11:55:00Z METER pro 2026-12-12T11:55:00Z ok used=33 "
                "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z")
        for last in ("2026-12-12T12:00:00Z METER pro 2026-12-12T12:00:00Z unreadable: down",
                     "2026-12-12T12:00:00Z METER pro malformed"):
            result = checkin.pool_result(pool, [], [good, last], settings, NOW, fleet="alpha")
            self.assertEqual((result["status"], result["used"], result["age_seconds"]), ("unknown", 33, 300))
            self.assertIn("unknown", result["flags"])

    def test_stale_and_unknown_percent_pools_keep_rules_without_estimates(self):
        pool = {"name": "pro", "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool]}}
        old = ("2026-12-12T11:00:00Z METER pro 2026-12-12T11:00:00Z ok used=33 "
               "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z")
        for history, status, used in (([], "unknown", None), ([old], "stale", 33)):
            result = checkin.pool_result(pool, [], history, settings, NOW, fleet="alpha")
            self.assertEqual((result["status"], result["used"], result["target"]), (status, used, 100))
            self.assertIsNone(result["day_target"])
            self.assertIsNone(result["rate_per_hour"])

    def test_stop_pending_only_for_current_percent_pool_at_line(self):
        meter = lib("meter")
        pool = {"name": "pro", "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 15}}
        history = []
        for used, at in ((40, NOW.replace(hour=0)), (70, NOW)):
            reading = meter.Reading(at, used, NOW - timedelta(days=2), NOW + timedelta(days=5))
            history.append(meter.fmt(at) + " " + meter.meter_text("pro", reading))
        result = checkin.check_in(settings, [], history, NOW, fleet="alpha")
        self.assertIn("stop_pending", result["pools"][0]["flags"])
        pool["coordination_only"] = True
        result = checkin.check_in(settings, [], history, NOW, fleet="alpha")
        self.assertNotIn("stop_pending", result["pools"][0]["flags"])

    def test_amount_budget_and_balance_have_no_percent_line(self):
        meter = lib("meter")
        pool = {"name": "cash", "unit": "amount", "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool]}}
        records = [{"id": "budget", "pool": "cash", "kind": "cap", "scope": {}, "value": 50}]
        history = []
        for balance, at in ((100, NOW - timedelta(hours=1)), (70, NOW)):
            row = meter.Reading(at, balance, NOW - timedelta(days=1), NOW + timedelta(days=1),
                                value_kind="balance_amount")
            history.append(meter.fmt(at) + " " + meter.meter_text("cash", row))
        result = checkin.pool_result(pool, records, history, settings, NOW, fleet="alpha")
        self.assertEqual((result["used"], result["budget"], result["thresholds"]),
                         (30, 50, [{"percent": 50, "amount": 25}, {"percent": 90, "amount": 45}]))
        for field in ("mark", "day_target", "pace"):
            self.assertNotIn(field, result)

    def test_targets_due_overrides_and_ceiling_use_shared_line(self):
        meter = lib("meter")
        pool = {"name": "pro", "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 1}}
        records = [{"id": "target", "pool": "pro", "kind": "target", "scope": {}, "value": 101,
                    "due": "start+96h"}]
        history = []
        for used, at in ((40, NOW.replace(hour=0)), (50, NOW)):
            row = meter.Reading(at, used, NOW - timedelta(days=2), NOW + timedelta(days=5))
            history.append(meter.fmt(at) + " " + meter.meter_text("pro", row))
        result = checkin.pool_result(pool, records, history, settings, NOW, fleet="alpha")
        self.assertEqual((result["target"], result["due"]), (101, "2026-12-14T12:00:00Z"))
        self.assertAlmostEqual(result["day_target"], 64.4)
        self.assertIn("behind_pace", result["flags"])
        records[0]["kind"] = "ceiling"
        result = checkin.pool_result(pool, records, history, settings, NOW, fleet="alpha")
        self.assertNotIn("behind_pace", result["flags"])
        records.append({"id": "day", "pool": "pro", "kind": "day-target", "scope": {}, "value": 110,
                        "day": "2026-12-12"})
        result = checkin.pool_result(pool, records, history, settings, NOW, fleet="alpha")
        self.assertEqual(result["day_target"], 110)

    def test_pending_window_keeps_a_line_without_inventing_projection(self):
        pool = {"name": "pro", "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 15}}
        history = ["2026-12-12T12:00:00Z METER pro 2026-12-12T12:00:00Z ok used=0 "
                   "start=2026-12-12T12:00:00Z resets=2026-12-19T12:00:00Z"]
        result = checkin.pool_result(pool, [], history, settings, NOW, fleet="alpha")
        self.assertEqual(result["window"]["state"], "pending-start")
        self.assertGreater(result["day_target"], 0)
        self.assertEqual(result["projection"], "unknown")
        self.assertIsNone(result["projected"])

    def test_drift_day_baseline_uses_the_window_in_force(self):
        pool = {"name": "pro", "window_hours": 4, "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 15}}
        history = ["2026-12-12T00:00:00Z METER pro 2026-12-12T00:00:00Z ok used=10 "
                   "start=2026-12-11T22:00:00Z resets=2026-12-12T02:00:00Z",
                   "2026-12-12T01:00:00Z METER pro 2026-12-12T01:00:00Z ok used=50 "
                   "start=2026-12-12T00:00:00Z resets=2026-12-12T20:00:00Z"]
        result = checkin.pool_result(pool, [], history, settings, NOW.replace(hour=1), fleet="alpha")
        self.assertEqual(result["window"]["start"], "2026-12-11T22:00:00Z")
        self.assertEqual(result["mark"], 55)
        self.assertIn("reset_mismatch", result["flags"])

    def test_first_drifting_reading_of_day_is_still_the_day_baseline(self):
        pool = {"name": "pro", "window_hours": 28, "meter": {"command": ["fake"]}}
        settings = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 15}}
        history = ["2026-12-11T23:00:00Z METER pro 2026-12-11T23:00:00Z ok used=10 "
                   "start=2026-12-11T22:00:00Z resets=2026-12-13T02:00:00Z",
                   "2026-12-12T00:00:00Z METER pro 2026-12-12T00:00:00Z ok used=20 "
                   "start=2026-12-12T00:00:00Z resets=2026-12-13T20:00:00Z",
                   "2026-12-12T01:00:00Z METER pro 2026-12-12T01:00:00Z ok used=40 "
                   "start=2026-12-12T00:00:00Z resets=2026-12-13T20:00:00Z"]
        result = checkin.pool_result(pool, [], history, settings, NOW.replace(hour=1), fleet="alpha")
        self.assertAlmostEqual(result["day_target"], 20 + 80 * 24 / 26)
        self.assertAlmostEqual(result["mark"], 20 + 80 / 26)

    def test_calendar_keeps_dst_transition_at_day_boundary(self):
        with mock.patch.dict(os.environ, {"TZ": "America/New_York"}):
            time.tzset()
            now = datetime(2026, 3, 8, 12, tzinfo=timezone.utc)
            pool = {"name": "pro", "meter": {"command": ["fake"]}}
            policy = {"budget": {"pools": [pool], "over_pace_percent": 5, "behind_pace_percent": 15}}
            history = ["2026-03-08T05:00:00Z METER pro 2026-03-08T05:00:00Z ok used=20 "
                       "start=2026-03-07T05:00:00Z resets=2026-03-10T04:00:00Z",
                       "2026-03-08T12:00:00Z METER pro 2026-03-08T12:00:00Z ok used=30 "
                       "start=2026-03-07T05:00:00Z resets=2026-03-10T04:00:00Z"]
            result = checkin.check_in(policy, [], history, now, fleet="alpha")["pools"][0]
            self.assertAlmostEqual(result["day_target"], 20 + 80 * 23 / 47)
            self.assertAlmostEqual(result["mark"], 20 + 80 * 7 / 47)

    def test_budget_help_quotes_the_input_example_strings(self):
        cli = lib("budget_cli")
        code, out, err = call_main(cli.main, ["--help"], lambda out, err: cli.Io(
            env={}, home=Path("/unused"), now=lambda: NOW, out=out, err=err))
        self.assertEqual(code, 0, err)
        self.assertIn('fleet: "example"', out)
        self.assertIn('dry-run: true', out)


if __name__ == "__main__":
    unittest.main()
