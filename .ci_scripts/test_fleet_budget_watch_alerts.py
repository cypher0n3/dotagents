"""Fleet Budget: Floors, amounts, window alarms, outages, and retry lifetime acceptance tests."""

from datetime import timedelta
import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_budget_test_support import WatchCase, yamlio


class AlertTests(WatchCase):
    def test_floor_reports_both_ranges_and_only_cap_can_breach(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(coordination_only=True))
        self.tick()
        self.now += timedelta(hours=3)
        self.used = 52
        self.tick()
        self.assertEqual(self.names(), [])
        self.assertEqual(self.names("BREACH"), [])
        self.assertEqual(self.names("FLOOR"), ["boss"])
        self.assertIn("coordination alone reaches", self.sent[0][1])
        self.assertIn("window_projected", self.sent[0][1])
        self.add_record("cap", "51")
        self.tick()
        self.assertEqual(self.names("BREACH"), ["boss"])
        self.tick()
        self.assertEqual(self.names("FLOOR"), ["boss"])

    def amount_pool(self, cap=True, balance=False):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(unit="amount", money=True))
        self.kind = "balance_amount" if balance else "used_amount"
        self.add_record("cap" if cap else "target", "100")

    def test_amount_thresholds_once_per_window_and_stop_at_cap(self):
        self.amount_pool()
        self.tick()
        for used in (50, 90, 100, 100):
            self.advance(used)
            self.tick()
        self.assertEqual(self.names("AMOUNT"), ["boss", "boss"])
        self.assertCountEqual(self.names("AMOUNT-STOP"), ["worker", "captain", "coord", "boss"])
        self.assertEqual(len(list((self.home / "operator").glob("*.md"))), 1)
        self.assertEqual(self.names("JUMP"), [])
        self.start = self.now
        self.reset = self.now + timedelta(days=1)
        self.advance(100)
        self.tick()
        self.assertEqual(len(self.names("AMOUNT-STOP")), 8)

    def test_amount_markers_survive_midnights_and_long_gaps_in_the_same_window(self):
        self.amount_pool()
        self.reset = self.now + timedelta(days=7)
        self.used = 100
        self.tick()
        sent = list(self.sent)
        for days in (1, 3):
            self.now += timedelta(days=days)
            self.tick()
            self.assertEqual(self.sent, sent)
            self.assertIn("already_sent: true", self.tick(dry=True)[1])

    def test_balance_amount_target_only_and_budget_absent(self):
        self.amount_pool(cap=False, balance=True)
        self.used = 200
        self.tick()
        self.advance(110)
        self.tick()
        self.assertEqual(self.names("AMOUNT"), ["boss", "boss"])
        self.assertEqual(self.names("AMOUNT-STOP"), [])
        self.assertTrue(any("spent=90" in text for _, text in self.sent))
        self.assertFalse((self.home / "operator").exists())

    def test_balance_used_is_spent_on_live_unchanged_dry_and_unreadable_ticks(self):
        self.amount_pool(cap=False, balance=True)
        for balance, spent in ((200, 0), (110, 90), (110, 90)):
            self.advance(balance)
            for dry in (False, True):
                code, output, err = self.tick(dry=dry)
                self.assertEqual(code, 0, err)
                row = yamlio.yaml_lite.loads(output)["pools"][0]
                self.assertEqual((row["status"], row["used"]), ("ok", spent))
        self.reading_error = "meter unavailable"
        self.advance(0)
        code, output, err = self.tick()
        self.assertEqual(code, 3, err)
        row = yamlio.yaml_lite.loads(output)["pools"][0]
        self.assertEqual((row["status"], row["used"]), ("unknown", 90))

    def test_distinct_drift_survives_midnights_and_book_pruning(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(window_hours=168))
        self.reset = self.start + timedelta(hours=180)
        self.tick()
        for days in (1, 3):
            self.now += timedelta(days=days)
            code, output, err = self.tick(dry=True)
            self.assertEqual(code, 0, err)
            drift = [row for row in yamlio.yaml_lite.loads(output)["alerts"] if row["kind"] == "WINDOW-DRIFT"]
            self.assertEqual([row["already_sent"] for row in drift], [True])
            self.tick()
            self.assertEqual(self.names("WINDOW-DRIFT"), ["boss"])
        self.reset += timedelta(hours=2)
        self.tick()
        self.assertEqual(self.names("WINDOW-DRIFT"), ["boss", "boss"])

    def test_blocked_drift_retries_today_and_expires_at_midnight(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(window_hours=168))
        self.reset = self.start + timedelta(hours=180)
        self.outcomes["boss"] = 12
        self.tick()
        self.advance(40)
        self.tick()
        self.assertEqual(self.names("WINDOW-DRIFT"), ["boss", "boss"])
        state = yamlio.load_yaml(self.state_path)
        state["pools"]["pro"]["amount_markers"] = {}
        self.state_path.write_text(yamlio.dump_yaml(state), encoding="utf-8")
        self.now += timedelta(days=1)
        self.tick()
        self.assertEqual(self.names("WINDOW-DRIFT"), ["boss", "boss"])

    def test_early_reset_and_drift_once_then_good_window(self):
        self.tick()
        self.start = self.now
        self.reset = self.now + timedelta(days=2)
        self.advance(1)
        self.tick()
        self.assertEqual(self.names("EARLY-RESET"), ["boss"])
        self.assertTrue(any("used_before=40" in text for _, text in self.sent))
        self.advance(1)
        self.tick()
        self.assertEqual(self.names("EARLY-RESET"), ["boss"])
        self.change_policy(lambda data: data["budget"]["pools"][0].update(window_hours=48))
        self.reset += timedelta(hours=4)
        self.advance(1)
        self.tick()
        self.tick()
        self.assertEqual(self.names("WINDOW-DRIFT"), ["boss"])
        self.advance(50)
        self.tick()
        self.assertEqual(self.names().count("worker"), 1)

    def test_moved_reset_with_no_use_is_stored_quietly(self):
        self.used = 0
        self.tick()
        before = yamlio.load_yaml(self.state_path)["pools"]["pro"]["last_sample"]["window"]
        self.start += timedelta(hours=2)
        self.reset += timedelta(hours=2)
        self.now += timedelta(hours=2)
        self.tick()
        self.assertEqual(self.names("EARLY-RESET"), [])
        self.assertEqual(self.sent, [])
        after = yamlio.load_yaml(self.state_path)["pools"]["pro"]["last_sample"]["window"]
        self.assertNotEqual(after, before)
        self.assertIn(lib("meter").fmt(self.reset), after)

    def test_down_and_up_and_stale_keep_last_reading(self):
        self.tick()
        self.reading_error = "meter unavailable"
        self.advance(0)
        code, output, _ = self.tick()
        self.assertEqual(code, 3)
        result = yamlio.yaml_lite.loads(output)["pools"][0]
        self.assertEqual((result["status"], result["used"], result["age_seconds"]), ("unknown", 40, 300))
        self.tick()
        self.assertEqual(self.names("METER-DOWN"), [])
        self.tick()
        self.assertEqual(self.names("METER-DOWN"), ["boss"])
        self.reading_error = ""
        self.advance(40)
        self.tick()
        self.assertEqual(self.names("METER-UP"), ["boss"])
        real_read = lib("meter").read
        with mock.patch.object(lib("meter"), "read", wraps=real_read):
            current = lib("meter").Reading(self.now - timedelta(hours=2), 40, self.start, self.reset)
            with mock.patch.object(lib("meter"), "read", return_value=current):
                # The command still uses fake herdr; tick() would replace this stale-reading boundary.
                with mock.patch.object(self, "herdr", return_value='{"result":{"agents":[]}}'):
                    code, output, _ = self.command("watch", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("status: ok", output)
        self.now += timedelta(hours=2)
        code, output, _ = self.tick(dry=True)
        self.assertEqual(code, 3)
        self.assertIn("status: stale", output)

    def test_jump_idle_fallback_and_no_live_member(self):
        self.tick()
        self.rows[0]["agent_status"] = "idle"
        self.advance(47)
        self.tick()
        self.assertCountEqual(self.names("JUMP"), ["boss", "captain"])
        self.rows = self.rows[1:]
        self.advance(54)
        self.tick()
        self.assertEqual(self.names("JUMP").count("boss"), 2)
        self.assertEqual(self.names("JUMP").count("captain"), 1)

    def test_retry_after_usage_falls_but_not_after_day_ends(self):
        self.tick()
        self.outcomes["worker"] = 12
        self.advance(50)
        self.tick()
        self.advance(45)
        self.tick()
        self.assertEqual(self.names().count("worker"), 2)
        self.now += timedelta(days=1)
        self.reset += timedelta(days=2)
        self.tick()
        self.assertEqual(self.names().count("worker"), 2)
        self.now += timedelta(days=1)
        self.tick()
        state = yamlio.load_yaml(self.state_path)
        self.assertFalse(any(entry["day"] == "2026-12-12" for pool in state["pools"].values()
                             for entry in pool["book"].values()))

    def test_missing_recipient_is_settled_and_not_retried(self):
        self.tick()
        self.outcomes["worker"] = 12
        self.advance(50)
        self.tick()
        self.rows = self.rows[1:]
        self.advance(50)
        self.tick()
        self.assertTrue(any("DELIVERY pro STOP worker missing" in line for line in self.events()))
        self.rows.insert(0, {"name": "worker", "pane_id": "w1:p1", "agent": "codex", "agent_status": "working"})
        self.tick()
        self.assertEqual(self.names().count("worker"), 1)


if __name__ == "__main__":
    unittest.main()
