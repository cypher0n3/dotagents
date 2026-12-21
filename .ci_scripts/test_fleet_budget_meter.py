"""Fleet Budget, Windows and Readings: meter amounts and stable event recording."""

from datetime import timedelta, timezone
import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import NOW

meter = lib("meter")


def sample(used=0, at=NOW, start=None, resets=None, kind="used_percent"):
    return meter.Reading(at, used, start or NOW - timedelta(hours=24),
                         resets or NOW + timedelta(hours=24), value_kind=kind)


def entries(*readings):
    return [f"{meter.fmt(item.read_at)} {meter.meter_text('pro', item)}" for item in readings]


class MeterReadingTests(unittest.TestCase):
    def test_values_and_amount_round_trip(self):
        for key, value in (("used_percent", 1000), ("used_amount", 1200), ("balance_amount", 1200)):
            text = f"{key}: {value}\nwindow_start: {meter.fmt(NOW)}\nresets_at: {meter.fmt(NOW + timedelta(days=1))}"
            got = meter.parse_output(text, NOW)
            self.assertEqual((got.used, got.value_kind), (value, key))
            self.assertEqual(meter.parse_meter_text(meter.meter_text("pro", got)), got)
            self.assertEqual(meter.parse_meter_text(meter.meter_text("pro", got) + " carried-from old.yaml"), got)

    def test_invalid_or_ambiguous_values(self):
        times = f"\nwindow_start: {meter.fmt(NOW)}\nresets_at: {meter.fmt(NOW + timedelta(days=1))}"
        for text in ("used_percent: 1001", "used_amount: -1", "balance_amount: true",
                     "used_percent: 2\nused_amount: 2", "used_amount: .inf", "balance_amount: '3'"):
            with self.subTest(text=text), self.assertRaises(meter.Unreadable):
                meter.parse_output(text + times, NOW)

    def test_jitter_pending_day_and_error_recording(self):
        old = sample(20)
        jitter = sample(20, at=NOW + timedelta(minutes=5), start=old.start + timedelta(seconds=30),
                        resets=old.resets + timedelta(seconds=30))
        self.assertFalse(meter.should_record(entries(old), "pro", jitter, False))
        moved = sample(20, resets=old.resets + timedelta(hours=1, seconds=1))
        self.assertTrue(meter.should_record(entries(old), "pro", moved, False))
        pending = sample(0, start=NOW, resets=NOW + timedelta(days=7))
        later = sample(0, at=NOW + timedelta(hours=4), start=NOW + timedelta(hours=4),
                       resets=NOW + timedelta(days=7, hours=4))
        self.assertFalse(meter.should_record(entries(pending), "pro", later, False))
        self.assertTrue(meter.should_record(entries(pending), "pro", later, True))
        tomorrow = sample(20, at=NOW + timedelta(days=1))
        self.assertTrue(meter.should_record(entries(old), "pro", tomorrow, False, timezone.utc))
        bad = meter.Reading(NOW, error="down")
        self.assertFalse(meter.should_record(entries(bad), "pro", bad, False))
        self.assertTrue(meter.should_record(entries(old), "pro", bad, False))
        self.assertTrue(meter.should_record(entries(bad), "pro", old, False))
        self.assertTrue(meter.should_record(["x METER pro junk"], "pro", old, False))

    def test_target_aware_window_mark(self):
        self.assertEqual(meter.mark(NOW, NOW - timedelta(hours=1), NOW + timedelta(hours=1), 101), 50.5)
        self.assertEqual(meter.mark(NOW + timedelta(days=2), NOW, NOW + timedelta(days=1), 101), 101)


class AmountTests(unittest.TestCase):
    def test_spent_from_balance_and_new_window(self):
        first = sample(1000, kind="balance_amount")
        current = sample(700, at=NOW + timedelta(hours=2), kind="balance_amount")
        self.assertEqual(meter.spent([first], current), 300)
        self.assertEqual(meter.spent([], current), 0)
        self.assertEqual(meter.spent([first], sample(200, kind="used_amount")), 200)
        reset = sample(1500, at=NOW + timedelta(days=2), start=NOW + timedelta(days=2),
                       resets=NOW + timedelta(days=3), kind="balance_amount")
        self.assertEqual(meter.spent([first, current], reset), 0)

    def test_short_window_recording_uses_scaled_tolerance(self):
        first = sample(1, start=NOW - timedelta(minutes=30), resets=NOW + timedelta(minutes=30))
        moved = sample(1, at=NOW + timedelta(minutes=1), start=first.start,
                       resets=first.resets + timedelta(minutes=7))
        self.assertTrue(meter.should_record(entries(first), "pro", moved, False, expected_hours=1))

    def test_local_day_boundary_is_explicit(self):
        first = sample(1, at=NOW.replace(hour=19, minute=59))
        current = sample(1, at=NOW.replace(hour=20))
        zone = timezone(timedelta(hours=4))
        self.assertTrue(meter.should_record(entries(first), "pro", current, False, zone))
        self.assertFalse(meter.should_record(entries(first), "pro", current, False, timezone.utc))

    def test_fake_meter_process_and_unreadable_carried_line(self):
        import sys
        text = (f"used_amount: 1200\nwindow_start: {meter.fmt(NOW)}\n"
                f"resets_at: {meter.fmt(NOW + timedelta(days=1))}")
        got = meter.read([sys.executable, "-c", f"print({text!r})"], 5, NOW)
        self.assertEqual((got.used, got.value_kind), (1200, "used_amount"))
        down = meter.read([sys.executable, "-c", "raise SystemExit(2)"], 5, NOW)
        self.assertFalse(down.ok)
        self.assertEqual(meter.parse_meter_text(meter.meter_text("pro", down) + " carried-from old.yaml"), down)
