"""Fleet Budget: Check-In, Window Objects, Day Lines, and Projections acceptance tests."""

from datetime import timedelta
import io
import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import CheckinCase, NOW, record_entry, yamlio

records = lib("budget_records")
tools = lib("tools")


class CheckinTests(CheckinCase):
    def report(self):
        code, out, err = self.command("check-in")
        self.assertIn(code, (0, 3), err)
        self.assertEqual((self.state / "pace.yaml").read_text(encoding="utf-8"),
                         yamlio.yaml_lite.stamp(out, tools.FLEET_BUDGET))
        return code, yamlio.yaml_lite.loads(out)

    def test_active_records_and_full_percent_result(self):
        store = records.Store(self.state / "budget-records.yaml", io.StringIO())
        saved = store.add(record_entry(value=101, due="start+96h"), NOW)
        store.add(record_entry("hold", until="2026-12-12T11:00:00Z"), NOW - timedelta(hours=2))
        self.history(self.sample(40, NOW.replace(hour=0)), self.sample(46, NOW - timedelta(hours=3)),
                     self.sample(50))
        code, result = self.report()
        self.assertEqual(code, 3)
        self.assertEqual(result["generated_at"], "2026-12-12T12:00:00Z")
        self.assertEqual(result["records"], [{**saved, "until": None}])
        pool = result["pools"][0]
        self.assertEqual(pool["target"], 101)
        self.assertEqual(pool["due"], "2026-12-14T12:00:00Z")
        self.assertAlmostEqual(pool["day_target"], 64.4)
        self.assertAlmostEqual(pool["mark"], 52.2)
        self.assertEqual(pool["pace"], "behind")
        self.assertAlmostEqual(pool["rate_per_hour"]["low"], 1)
        self.assertAlmostEqual(pool["rate_per_hour"]["high"], 5 / 3)
        self.assertIn("projected", pool)
        self.assertIn("exhausts_at", pool)
        self.assertEqual(result["alerts_today"], [])
        self.assertEqual(self.herdr.calls, [])

    def test_stale_unknown_and_last_readable_usage(self):
        self.history(self.sample(30, NOW - timedelta(hours=1)),
                     "2026-12-12T12:00:00Z METER cash 2026-12-12T12:00:00Z unreadable: down")
        code, result = self.report()
        self.assertEqual(code, 3)
        stale, unknown = result["pools"]
        self.assertEqual((stale["status"], stale["used"], stale["age_seconds"]), ("stale", 30, 3600))
        self.assertEqual(unknown["status"], "unknown")
        self.assertIsNone(unknown["used"])
        self.assertIn("down", unknown["reason"])
        self.assertTrue(lib("duty_flags").result_flagged(self.state / "pace.yaml"))
        self.history(self.sample(30, NOW - timedelta(minutes=5)),
                     "2026-12-12T12:00:00Z METER pro 2026-12-12T12:00:00Z unreadable: offline")
        _, result = self.report()
        self.assertEqual((result["pools"][0]["status"], result["pools"][0]["used"]), ("unknown", 30))

    def test_ceiling_suppresses_behind_and_amount_uses_cap_and_balance(self):
        store = records.Store(self.state / "budget-records.yaml", io.StringIO())
        store.add(record_entry("ceiling", 101), NOW)
        store.add(record_entry("target", 80, pool="cash"), NOW)
        store.add(record_entry("cap", 50, pool="cash"), NOW)
        self.history(self.sample(40, NOW.replace(hour=0)), self.sample(40),
                     self.sample(100, NOW - timedelta(hours=1), pool="cash", kind="balance_amount"),
                     self.sample(70, pool="cash", kind="balance_amount"))
        code, result = self.report()
        self.assertEqual(code, 0)
        pro, cash = result["pools"]
        self.assertNotIn("behind_pace", pro["flags"])
        self.assertEqual((cash["used"], cash["unit"], cash["budget"]), (30, "amount", 50))
        self.assertEqual(cash["thresholds"], [{"percent": 50, "amount": 25}, {"percent": 90, "amount": 45}])
        # An amount pool with a target is paced in its own unit (Fleet Budget, Amount Pools).
        self.assertEqual(cash["target"], 80)
        self.assertIn(cash["pace"], ("on the mark", "over", "behind"))

    def test_window_command_and_drift_preserve_stop_line(self):
        data = yamlio.load_yaml(self.policy_path)
        data["budget"]["pools"][0]["window_hours"] = 168
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.history(self.sample(40, NOW.replace(hour=0)), self.sample(50, resets=NOW + timedelta(days=6)))
        code, out, err = self.command("window", "pro")
        self.assertEqual(code, 0, err)
        window = yamlio.yaml_lite.loads(out)
        self.assertEqual((window["pool"], window["drift"], window["length_hours"]), ("pro", "length", 168))
        _, result = self.report()
        self.assertEqual(result["pools"][0]["window"], {key: value for key, value in window.items() if key != "pool"})
        self.assertIn("reset_mismatch", result["pools"][0]["flags"])
        self.assertIsInstance(result["pools"][0]["day_target"], (int, float))
        self.assertEqual(self.command("window", "missing")[0], 1)

    def test_pending_and_short_projection_are_explicit(self):
        self.history(self.sample(0, start=NOW, resets=NOW + timedelta(days=7)))
        _, result = self.report()
        pool = result["pools"][0]
        self.assertEqual(pool["window"]["state"], "pending-start")
        self.assertGreater(pool["day_target"], 0)
        self.assertEqual(pool["projection"], "unknown")
        self.assertEqual(pool["baseline_hours"], 0)

    def test_read_commands_persist_unambiguous_record_repairs(self):
        path = self.state / "budget-records.yaml"
        saved = records.Store(path, io.StringIO()).add(record_entry(), NOW)
        drift = "\ufeff" + yamlio.dump_yaml({"records": [saved]}).replace("kind: target", "kind: TARGET")
        self.history(self.sample(), self.sample(pool="cash", kind="used_amount"))
        for words in (("check-in",), ("window", "pro"), ("hints", "pro")):
            with self.subTest(command=words):
                path.write_text(drift, encoding="utf-8")
                code, _, err = self.command(*words)
                self.assertEqual(code, 0, err)
                self.assertNotEqual(path.read_text(encoding="utf-8"), drift)
                self.assertEqual(yamlio.load_yaml(path)["records"][0]["kind"], "target")
                self.assertIn("saved the original", err)

    def test_hints_command_shows_record_and_learned_values(self):
        self.history("2026-12-12T10:00:00Z BURN pro small low 3",
                     "2026-12-12T11:00:00Z BURN pro small low 5")
        code, out, err = self.command("hints", "pro")
        self.assertEqual(code, 0, err)
        self.assertEqual(yamlio.yaml_lite.loads(out)[0]["value"], 4)
        store = records.Store(self.state / "budget-records.yaml", io.StringIO())
        store.add(record_entry("cost-hint", 2, scope={"model": ["small"], "effort": "low"}), NOW)
        code, out, err = self.command("hints", "pro")
        self.assertEqual(code, 0, err)
        hint = yamlio.yaml_lite.loads(out)[0]
        self.assertEqual((hint["value"], hint["source"]), (2, "record"))
        self.assertEqual(self.command("hints", "missing")[0], 1)


if __name__ == "__main__":
    unittest.main()
