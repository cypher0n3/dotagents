"""Fleet Budget: window/day markers, dry-run sample isolation, and repair acceptance tests."""

from datetime import timedelta
import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_budget_test_support import WatchCase, yamlio


class MarkerTests(WatchCase):
    def test_line_can_return_to_an_earlier_value_and_arm_again(self):
        self.tick()
        for line in (50, 55, 50):
            self.add_record("day-target", str(line))
            self.advance(line)
            self.tick()
        self.assertEqual(self.names().count("worker"), 3)

    def test_restop_boundary_and_small_change(self):
        self.tick()
        for line in (50, 50.4, 50.5, 50.1, 50):
            self.add_record("day-target", str(line))
            self.advance(line)
            self.tick()
        self.assertEqual(self.names().count("worker"), 3)

    def test_window_jitter_does_not_rearm_but_a_reset_does(self):
        self.tick()
        self.advance(50)
        self.tick()
        self.start += timedelta(seconds=5)
        self.reset += timedelta(seconds=5)
        self.advance(50)
        self.tick()
        self.assertEqual(self.names().count("worker"), 1)
        self.start = self.now
        self.reset = self.now + timedelta(days=2)
        self.advance(50)
        self.tick()
        self.assertEqual(self.names().count("worker"), 2)

    def test_daily_first_meter_and_unchanged_tick_sample(self):
        self.tick()
        first = [line for line in self.events() if "METER pro" in line]
        self.advance(40)
        self.tick()
        self.assertEqual(len([line for line in self.events() if "METER pro" in line]), len(first))
        sample = yamlio.load_yaml(self.state_path)["pools"]["pro"]["last_sample"]
        self.assertEqual(sample["read_at"], "2026-12-12T12:05:00Z")
        self.now += timedelta(hours=13)
        self.reset += timedelta(days=1)
        self.tick()
        self.assertGreater(len([line for line in self.events() if "METER pro" in line]), len(first))

    def test_dry_run_records_meter_but_never_alerts_or_state(self):
        self.tick()
        records = self.state_path.with_name("budget-records.yaml")
        before = (self.state_path.read_bytes(), records.read_bytes())
        self.advance(52)
        self.tick(dry=True)
        self.assertEqual((self.state_path.read_bytes(), records.read_bytes()), before)
        text = next(lib("meter").event_text(line) for line in self.events()
                    if "METER pro" in line and "used=52" in line)
        self.assertTrue(text.endswith(" dry-run"))
        reading = lib("meter").parse_meter_text(text)
        self.assertEqual(reading.used, 52)
        self.assertEqual(lib("meter").parse_meter_text(text + " carried-from 2026-12-12"), reading)
        self.assertFalse(any("STOP pro" in line or "BREACH pro" in line for line in self.events()))
        self.assertEqual(self.pushes, [])
        self.tick()
        self.assertEqual(self.names().count("worker"), 1)

    def test_dry_run_meter_suffix_keeps_amount_and_unreadable_readings(self):
        meter = lib("meter")
        readings = [meter.Reading(self.now, 25, self.start, self.reset, value_kind="balance_amount"),
                    meter.Reading(self.now, error="meter offline")]
        for reading in readings:
            with self.subTest(kind=reading.value_kind, error=reading.error):
                text = meter.meter_text("pro", reading, dry_run=True)
                parsed = meter.parse_meter_text(text)
                self.assertEqual((parsed.used, parsed.error, parsed.value_kind),
                                 (reading.used, reading.error, reading.value_kind))
                self.assertEqual(meter.recorded(["stamp " + text], "pro", self.now, 1800), parsed)
                self.assertFalse(meter.should_record(["stamp " + text], "pro", reading, False))

    def test_dry_run_without_state_uses_previous_meter_for_jump(self):
        self.tick()
        self.state_path.unlink()
        self.advance(47)
        self.tick(dry=True)
        self.advance(47)
        self.tick()
        self.assertEqual(self.names("JUMP").count("boss"), 1)

    def test_baseline_survives_reported_start_drifting_across_midnight(self):
        midnight = self.now.replace(hour=0)
        first = lib("meter").Reading(midnight, 10, midnight - timedelta(hours=2), midnight + timedelta(hours=2))
        current = lib("meter").Reading(midnight + timedelta(hours=1), 50,
                                       midnight + timedelta(minutes=30), first.resets)
        window = lib("budget_window").resolve([first], current, 4)
        rules = lib("budget_watch_rules")
        tick = rules.Tick({"window_hours": 4}, {}, [], current, [first, current],
                          lib("budget_lines").Calendar(), None, "2026-12-12", None, window)
        line = lib("budget_lines").day_line(window, rules.baseline(tick), lib("budget_lines").Rules(),
                                            current.read_at, tick.calendar)
        self.assertEqual(line.start_value, 10)
        self.assertEqual(line.mark, 55)

    def test_live_and_dry_run_take_the_same_nonwaiting_lock(self):
        lockfile = lib("lockfile")
        lock = self.state_path.parent / "budget-watch"
        with lockfile.single_instance(lock, lib("errors").FleetError):
            for dry in (False, True):
                code, out, err = self.tick(dry=dry)
                self.assertEqual(code, 0)
                self.assertEqual(out, "")
                self.assertIn("lock is held", err)
        self.assertFalse(self.state_path.exists())

    def test_bad_state_refuses_without_sending_and_repair_is_dry_run_safe(self):
        self.tick()
        raw = self.state_path.read_text()
        self.state_path.write_text('\ufeff' + raw)
        self.tick(dry=True)
        self.assertTrue(self.state_path.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.tick()
        self.assertFalse(self.state_path.read_bytes().startswith(b'\xef\xbb\xbf'))
        broken = "pools:\n  pro:\n    down: maybe\n"
        self.state_path.write_text(broken)
        self.assertEqual(self.tick()[0], 1)
        self.assertEqual(self.state_path.read_text(), broken)
        self.assertEqual(self.sent, [])

    def test_each_pool_finishes_even_when_the_first_meter_fails(self):
        self.change_policy(lambda data: data["budget"]["pools"].append({
            **data["budget"]["pools"][0], "name": "other"}))
        now = self.now
        good = lib("meter").Reading(now, 20, self.start, self.reset)
        bad = lib("meter").Reading(now, error="unreadable")
        with mock.patch.object(lib("meter"), "read", side_effect=[bad, good]), \
                mock.patch.object(self, "herdr", return_value='{"result":{"agents":[]}}'):
            code, out, _ = self.command("watch", "--dry-run")
        self.assertEqual(code, 3)
        rows = yamlio.yaml_lite.loads(out)["pools"]
        self.assertEqual([(row["pool"], row["status"]) for row in rows], [("pro", "unknown"), ("other", "ok")])


if __name__ == "__main__":
    unittest.main()
