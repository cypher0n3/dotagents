"""Fleet Budget: pool isolation, dry-run state validation, and failed delivery recovery."""

from datetime import timedelta
import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_budget_test_support import WatchCase, yamlio


class ErrorTests(WatchCase):
    def test_inbox_error_is_reported_and_recovery_retries_once(self):
        blocked = self.home / "blocked-inbox"
        blocked.write_text("file, not a directory")
        self.change_policy(lambda data: data["quartermaster"].update(operator_inbox=str(blocked)))
        self.tick()
        self.advance(52)
        code, out, err = self.tick()
        self.assertEqual(code, 1)
        self.assertIn("blocked-inbox", err)
        self.assertEqual(self.names("BREACH"), ["boss"])
        rows = yamlio.yaml_lite.loads(out)["pools"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "unknown")
        self.change_policy(lambda data: data["quartermaster"].update(operator_inbox=str(self.home / "operator")))
        self.tick()
        self.assertEqual(self.names("BREACH"), ["boss"])

    def test_amount_stop_is_not_repeated_after_an_inbox_failure_crosses_midnight(self):
        blocked = self.home / "blocked-inbox"
        blocked.write_text("file, not a directory")
        self.change_policy(lambda data: data["quartermaster"].update(operator_inbox=str(blocked)))
        self.change_policy(lambda data: data["budget"]["pools"][0].update(unit="amount"))
        self.add_record("cap", "100")
        self.kind = "used_amount"
        self.reset = self.now + timedelta(days=7)
        self.used = 100
        self.tick()
        self.now += timedelta(days=1)
        self.tick()
        self.assertEqual(self.names("AMOUNT-STOP").count("worker"), 1)

    def test_meter_process_errors_do_not_end_the_remaining_pools(self):
        self.change_policy(lambda data: data["budget"]["pools"].append({
            **data["budget"]["pools"][0], "name": "other"}))
        good = lib("meter").Reading(self.now, 20, self.start, self.reset)
        with mock.patch.object(lib("meter"), "read", side_effect=[OSError("broken meter"), good]), \
                mock.patch.object(self, "herdr", return_value='{"result":{"agents":[]}}'):
            code, out, _ = self.command("watch", "--dry-run")
        self.assertEqual(code, 1)
        self.assertEqual([row["pool"] for row in yamlio.yaml_lite.loads(out)["pools"]], ["pro", "other"])

    def test_unknown_first_reading_has_no_invented_usage(self):
        self.reading_error = "unreadable meter"
        code, out, _ = self.tick(dry=True)
        self.assertEqual(code, 3)
        row = yamlio.yaml_lite.loads(out)["pools"][0]
        self.assertIsNone(row["used"])
        self.assertIsNone(row["age_seconds"])
        self.assertFalse(self.state_path.exists())

    def test_amount_without_any_budget_has_no_thresholds(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(unit="amount"))
        self.assertEqual(self.command("end", "pro", "target")[0], 0)
        self.kind = "used_amount"
        self.used = 200
        self.tick()
        self.assertEqual(self.sent, [])

    def test_empty_policy_takes_a_tick_and_writes_empty_state(self):
        self.change_policy(lambda data: data["budget"].update(pools=[]))
        self.assertEqual(self.tick()[0], 0)
        self.assertEqual(yamlio.load_yaml(self.state_path), {"pools": {}})

    def test_state_with_bad_date_or_timestamp_is_refused_before_delivery(self):
        self.tick()
        state = yamlio.load_yaml(self.state_path)
        state["pools"]["pro"]["last_sample"]["read_at"] = "yesterday"
        self.state_path.write_text(yamlio.dump_yaml(state))
        self.assertEqual(self.tick()[0], 1)
        self.assertEqual(self.sent, [])

    def failures(self, count):
        self.reading_error = "unavailable"
        for _ in range(count):
            self.advance(40)
            self.tick()
        self.reading_error = ""

    def test_two_outages_in_one_day_each_get_a_recovery(self):
        self.tick()
        for _ in range(2):
            self.failures(3)
            self.advance(40)
            self.tick()
        self.assertEqual(self.names("METER-DOWN"), ["boss", "boss"])
        self.assertEqual(self.names("METER-UP"), ["boss", "boss"])

    def test_old_down_mark_without_failure_count_sends_no_up(self):
        self.tick()
        state = yamlio.load_yaml(self.state_path)
        state["pools"]["pro"]["down"] = True
        state["pools"]["pro"].pop("failures")
        self.state_path.write_text(yamlio.dump_yaml(state), encoding="utf-8")
        self.advance(40)
        self.tick()
        self.assertEqual(self.names("METER-UP"), [])

    def test_failures_below_the_threshold_send_nothing(self):
        self.tick()
        for count in (1, 2):
            self.failures(count)
            self.advance(40)
            self.tick()
        self.assertEqual(self.names("METER-DOWN") + self.names("METER-UP"), [])
        self.assertEqual(yamlio.load_yaml(self.state_path)["pools"]["pro"]["failures"], 0)

    def test_down_after_threshold_once_then_one_up(self):
        self.tick()
        self.failures(2)
        self.assertEqual(self.names("METER-DOWN"), [])
        self.failures(1)
        self.assertEqual(self.names("METER-DOWN"), ["boss"])
        self.failures(3)
        self.assertEqual(self.names("METER-DOWN"), ["boss"])
        self.assertEqual(yamlio.load_yaml(self.state_path)["pools"]["pro"]["failures"], 6)
        self.advance(40)
        self.tick()
        self.tick()
        self.assertEqual(self.names("METER-UP"), ["boss"])
        self.assertEqual(yamlio.load_yaml(self.state_path)["pools"]["pro"]["failures"], 0)

    def test_a_rule_failing_after_a_recovery_read_keeps_the_pool_down(self):
        """R-FLEET-216: a failed tick saves the pool as it was, so the next good tick sends the METER-UP."""
        self.tick()
        self.failures(3)
        self.assertEqual(self.names("METER-DOWN"), ["boss"])
        self.advance(40)
        # A fake: no real rule can be made to raise on demand.
        with mock.patch.object(lib("budget_watch_rules"), "window_alerts", side_effect=ValueError("broken rule")):
            self.assertEqual(self.tick()[0], 1)
        saved = yamlio.load_yaml(self.state_path)["pools"]["pro"]
        self.assertEqual((saved["down"], saved["failures"]), (True, 3))
        self.assertEqual(self.names("METER-UP"), [])
        self.advance(40)
        self.tick()
        self.tick()
        self.assertEqual(self.names("METER-UP"), ["boss"])

    def test_down_threshold_is_a_budget_setting(self):
        self.change_policy(lambda data: data["budget"].update(meter_down_reads=1))
        self.tick()
        self.failures(1)
        self.assertEqual(self.names("METER-DOWN"), ["boss"])

    def test_pool_meter_timeout_is_honored(self):
        bare, explicit = {"command": ["fake-meter"]}, {"command": ["fake-meter"], "timeout_seconds": 45}
        grok, claude, unnamed = {"agent_kind": "grok"}, {"agent_kind": "claude"}, {"name_pattern": "w-*"}
        cases = ((bare, [], 10), (explicit, [], 45), (bare, [grok], 70),
                 (bare, [{"agent_kind": "GROK"}, {"agent_kind": "grok", "name_pattern": "g-*"}], 70),
                 (explicit, [grok], 45), (bare, [grok, unnamed], 10), (bare, [grok, claude], 10), (bare, [claude], 10))
        for meter_settings, members, expected in cases:
            self.change_policy(lambda data, value=meter_settings, seats=members:
                               data["budget"]["pools"][0].update(meter=value, members=seats))
            reading = lib("meter").Reading(self.now, self.used, self.start, self.reset)
            with mock.patch.object(lib("meter"), "read", return_value=reading) as read, \
                    mock.patch.object(self, "herdr", return_value='{"result":{"agents":[]}}'):
                self.assertEqual(self.command("watch", "--dry-run")[0], 0)
            self.assertEqual(read.call_args.args[1], expected)

    def test_stale_unchanged_meter_uses_saved_sample_and_dry_run_does_not_refresh_it(self):
        self.tick()
        self.now += timedelta(minutes=5)
        self.assertEqual(self.tick()[0], 0)
        self.now += timedelta(minutes=31)
        code, out, _ = self.tick(dry=True)
        row = yamlio.yaml_lite.loads(out)["pools"][0]
        self.assertEqual(code, 3)
        self.assertEqual(row["status"], "stale")
        self.assertEqual(row["age_seconds"], 1860)
        self.assertEqual(row["used"], 40)
        for _ in range(3):
            self.assertEqual(self.tick()[0], 3)
        self.assertEqual(self.names("METER-DOWN"), ["boss"])
        self.advance(41)
        self.assertEqual(self.tick()[0], 0)
        self.assertEqual(self.names("METER-UP"), ["boss"])

    def test_unreadable_reports_newest_saved_sample_age(self):
        self.tick()
        self.advance(40)
        self.tick()
        self.advance(40)
        self.reading_error = "offline"
        code, out, _ = self.tick()
        row = yamlio.yaml_lite.loads(out)["pools"][0]
        self.assertEqual(code, 3)
        self.assertEqual(row["used"], 40)
        self.assertEqual(row["age_seconds"], 300)

    def test_jump_uses_the_tick_before_an_unchanged_stretch(self):
        self.tick()
        for _ in range(72):
            self.advance(40)
            self.assertEqual(self.tick()[0], 0)
        self.advance(47)
        self.tick()
        text = next(text for name, text in self.sent if name == "boss" and text.startswith("JUMP "))
        self.assertIn("minutes=5", text)


if __name__ == "__main__":
    unittest.main()
