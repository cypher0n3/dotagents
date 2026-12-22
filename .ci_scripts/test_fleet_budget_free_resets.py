"""Fleet Budget: free resets a pool can still use (Windows and Readings, Check-In, Early and Free Resets)."""

from dataclasses import replace
import json
from datetime import timedelta
import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_budget_test_support import NOW, WatchCase, sender, yamlio

meter = lib("meter")
TIMES = f"window_start: {meter.fmt(NOW)}\nresets_at: {meter.fmt(NOW + timedelta(days=1))}\nused_percent: 10\n"


class FreeResetReadingTests(unittest.TestCase):
    def test_free_reset_values_round_trip_on_the_meter_line(self):
        expires = meter.fmt(NOW + timedelta(days=2))
        text = TIMES + f"resets_available: 2\nresets_applicable: true\nresets_expire_at: {expires}\n"
        got = meter.parse_output(text, NOW)
        self.assertEqual((got.resets_available, got.resets_applicable, meter.fmt(got.resets_expire_at)),
                         (2, True, expires))
        line = meter.meter_text("pro", got)
        self.assertIn(f"free_resets=2 applicable=true free_expires={expires}", line)
        self.assertEqual(meter.parse_meter_text(line), got)
        partial = meter.parse_output(TIMES + "resets_applicable: false\n", NOW)
        self.assertEqual((partial.resets_available, partial.resets_applicable), (None, False))
        self.assertEqual(meter.parse_meter_text(meter.meter_text("pro", partial)), partial)

    def test_a_count_of_applicable_resets_reads_as_a_flag(self):
        for count, expected in (("0", False), ("1", True), ("2", True)):
            with self.subTest(count=count):
                got = meter.parse_output(TIMES + f"resets_applicable: {count}\n", NOW)
                self.assertIs(got.resets_applicable, expected)

    def test_wrong_free_reset_values_are_unreadable(self):
        for extra in ("resets_available: -1", "resets_available: 1.5", "resets_available: true",
                      "resets_applicable: -1", "resets_applicable: 1.5", "resets_applicable: yes",
                      "resets_applicable: null", "resets_expire_at: soon", "resets_expire_at: 2026-12-14T00:00:00"):
            with self.subTest(extra=extra), self.assertRaises(meter.Unreadable):
                meter.parse_output(TIMES + extra + "\n", NOW)

    def test_a_change_of_free_resets_is_a_change_of_the_reading(self):
        old = meter.parse_output(TIMES, NOW)
        entries = [f"{meter.fmt(NOW)} {meter.meter_text('pro', old)}"]
        self.assertFalse(meter.should_record(entries, "pro", replace(old, read_at=NOW + timedelta(minutes=5)), False))
        self.assertTrue(meter.should_record(entries, "pro", replace(old, resets_available=1), False))
        self.assertTrue(meter.should_record(entries, "pro", replace(old, resets_applicable=True), False))


class FreeResetWatchTests(WatchCase):
    def setUp(self):
        super().setUp()
        self.free = {}
        self.add_record("day-target", "100")

    def tick(self, dry=False):
        reading = replace(meter.Reading(self.now, self.used, self.start, self.reset), **self.free)
        rows = json.dumps({"result": {"agents": self.rows}})
        with mock.patch.object(meter, "read", return_value=reading), \
                mock.patch.object(sender, "proc_runner", side_effect=self.fake_send), \
                mock.patch.object(self, "herdr", return_value=rows):
            return self.command("watch", *(["--dry-run"] if dry else []))

    def test_usable_reset_is_told_once_per_window_near_100(self):
        self.free = {"resets_available": 1, "resets_applicable": True}
        self.used = 90
        self.tick()
        self.assertEqual(self.names("RESET-USABLE"), [])
        self.advance(96)
        self.tick()
        self.advance(97)
        self.tick()
        self.assertEqual(self.names("RESET-USABLE"), ["boss"])
        self.assertTrue(any(line.startswith("RESET-USABLE pro used=96 available=1") for line in self.events_text()))
        self.start, self.reset = self.now, self.now + timedelta(days=2)
        self.advance(98)
        self.tick()
        self.assertEqual(self.names("RESET-USABLE"), ["boss", "boss"])

    def test_a_reset_that_cannot_be_applied_is_not_told(self):
        self.free = {"resets_available": 1, "resets_applicable": False}
        self.used = 99
        self.tick()
        self.assertEqual(self.names("RESET-USABLE"), [])

    def test_projected_to_reach_100_before_the_reset_is_told(self):
        self.free = {"resets_available": 1, "resets_applicable": True}
        self.used = 40
        self.tick()
        self.now += timedelta(hours=3)
        self.used = 70
        self.tick()
        self.assertEqual(self.names("RESET-USABLE"), ["boss"])

    def test_expiring_reset_is_told_once_per_day(self):
        self.free = {"resets_available": 1, "resets_expire_at": NOW + timedelta(days=4)}
        self.tick()
        self.assertEqual(self.names("RESET-EXPIRING"), [])
        self.free["resets_expire_at"] = NOW + timedelta(days=2)
        self.advance(40)
        self.tick()
        self.advance(40)
        self.tick()
        self.assertEqual(self.names("RESET-EXPIRING"), ["boss"])
        self.now += timedelta(days=1)
        self.tick()
        self.assertEqual(self.names("RESET-EXPIRING"), ["boss", "boss"])
        self.free["resets_available"] = 0
        self.now += timedelta(days=1)
        self.tick()
        self.assertEqual(self.names("RESET-EXPIRING"), ["boss", "boss"])

    def test_check_in_shows_free_resets_per_pool(self):
        expires = NOW + timedelta(days=2)
        self.free = {"resets_available": 1, "resets_applicable": False, "resets_expire_at": expires}
        self.tick()
        code, out, err = self.command("check-in")
        self.assertEqual(code, 0, err)
        pool = yamlio.yaml_lite.loads(out)["pools"][0]
        self.assertEqual(pool["free_resets"], {"available": 1, "applicable": False, "expires_at": meter.fmt(expires)})
        self.free = {}
        self.advance(41)
        self.tick()
        code, out, err = self.command("check-in")
        self.assertNotIn("free_resets", yamlio.yaml_lite.loads(out)["pools"][0])

    def events_text(self):
        return [entry.split(" ", 1)[1] for entry in self.events()]


if __name__ == "__main__":
    unittest.main()
