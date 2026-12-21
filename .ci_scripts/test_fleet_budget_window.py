"""Fleet Budget, Window Objects: pending starts, jitter, early resets, and drift fallback."""

from datetime import timedelta
import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import NOW

meter = lib("meter")
window = lib("budget_window")


def reading(used=20, at=NOW, start=None, resets=None):
    return meter.Reading(at, used, start or NOW - timedelta(days=2), resets or NOW + timedelta(days=5))


class WindowTests(unittest.TestCase):
    def test_early_reset_and_previous(self):
        old = reading(at=NOW - timedelta(minutes=5))
        current = reading(1, start=NOW, resets=NOW + timedelta(days=7))
        got = window.resolve([old], current, 168)
        self.assertTrue(got.early_reset)
        self.assertEqual((got.start, got.resets_at, got.drift, got.previous),
                         (current.start, current.resets, "none", old))

    def test_jitter_retains_window_and_short_window_tolerance(self):
        old = reading(at=NOW - timedelta(minutes=5))
        jitter = reading(start=old.start + timedelta(seconds=30), resets=old.resets + timedelta(seconds=30))
        got = window.resolve([old], jitter, 168)
        self.assertFalse(got.early_reset)
        self.assertEqual((got.start, got.resets_at, got.drift), (old.start, old.resets, "none"))
        short = reading(at=NOW - timedelta(minutes=5), start=NOW - timedelta(minutes=30),
                        resets=NOW + timedelta(minutes=30))
        shifted = reading(start=short.start, resets=short.resets + timedelta(minutes=7))
        self.assertEqual(window.resolve([short], shifted, 1).drift, "length")
        self.assertEqual(window.resolve([short], shifted, None).drift, "moved")
        boundary = reading(start=short.start, resets=short.resets + timedelta(minutes=6))
        self.assertEqual(window.resolve([short], boundary, 1).drift, "none")

    def test_pending_for_hours_then_started(self):
        first = reading(0, start=NOW, resets=NOW + timedelta(days=7))
        later = reading(0, at=NOW + timedelta(hours=4), start=NOW + timedelta(hours=4),
                        resets=NOW + timedelta(days=7, hours=4))
        got = window.resolve([first], later, 168)
        self.assertEqual((got.state, got.start, got.drift), ("pending-start", later.read_at, "none"))
        started = reading(1, at=later.read_at + timedelta(minutes=5), start=later.start, resets=later.resets)
        got = window.resolve([first, later], started, 168)
        self.assertEqual((got.state, got.start, got.previous, got.drift), ("started", later.start, None, "none"))

    def test_length_and_moved_drift_keep_last_good_then_fallback(self):
        old = reading(at=NOW - timedelta(minutes=5))
        for hours, expected in ((170, "length"), (169.25, "moved")):
            bad = reading(start=old.start + timedelta(minutes=30), resets=old.start + timedelta(hours=hours))
            with self.subTest(drift=expected):
                got = window.resolve([old], bad, 168)
                self.assertEqual((got.drift, got.start, got.resets_at), (expected, old.start, old.resets))
                again = reading(at=NOW + timedelta(minutes=5), start=bad.start, resets=bad.resets)
                got = window.resolve([old, bad], again, 168)
                self.assertEqual((got.drift, got.start), (expected, old.start))
                after = reading(at=old.resets + timedelta(minutes=1), resets=bad.resets + timedelta(days=7))
                got = window.resolve([old, bad, again], after, 168)
                self.assertEqual(got.resets_at, after.resets)
                self.assertEqual(got.resets_at - got.start, timedelta(hours=168))
        got = window.resolve([], reading(resets=NOW + timedelta(days=8)), 168)
        self.assertEqual(got.drift, "length")
        self.assertEqual(got.length_hours, 168)

    def test_unreadable_history_and_inputs(self):
        current = reading()
        bad = meter.Reading(NOW, error="down")
        self.assertEqual(window.resolve([bad], current, None).drift, "none")
        with self.assertRaises(ValueError):
            window.resolve([], bad, None)

    def test_same_second_history_is_not_lost(self):
        old = reading()
        current = reading(1, start=NOW, resets=NOW + timedelta(days=7))
        got = window.resolve([old, current], current, 168)
        self.assertTrue(got.early_reset)
        self.assertEqual(got.previous, old)
