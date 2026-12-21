"""Fleet Budget, Day Lines and Projections: pure arithmetic across calendar boundaries."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import unittest

from agent_fleet_test_support import lib

meter = lib("meter")
windows = lib("budget_window")
lines = lib("budget_lines")
UTC = timezone.utc
START = datetime(2026, 12, 8, tzinfo=UTC)


def reading(hours, used, start=START, length=168):
    return meter.Reading(start + timedelta(hours=hours), used, start, start + timedelta(hours=length))


def window(start=START, length=168):
    return windows.resolve([], reading(12, 5, start, length), length)


class DayLineTests(unittest.TestCase):
    def test_partial_first_and_last_day_and_target_above_100(self):
        start = START + timedelta(hours=12)
        got = lines.day_line(window(start, 48), 30, lines.Rules(target=101), start + timedelta(hours=6),
                             lines.Calendar())
        self.assertEqual(got.start_value, 0)
        self.assertAlmostEqual(got.day_target, 25.25)
        self.assertAlmostEqual(got.mark, 12.625)
        end = start + timedelta(hours=47)
        got = lines.day_line(window(start, 48), 80, lines.Rules(target=101), end, lines.Calendar())
        self.assertEqual(got.day_target, 101)
        self.assertAlmostEqual(got.mark, 80 + 21 * 11 / 12)

    def test_due_and_early_reset(self):
        rules = lines.Rules(target=99, due=timedelta(hours=95))
        got = lines.day_line(window(), 0, rules, START + timedelta(hours=12), lines.Calendar())
        self.assertAlmostEqual(got.day_target, 99 * 24 / 95)
        reset = START + timedelta(days=2, hours=6)
        old = reading(48, 40)
        new = reading(1, 1, reset)
        win = windows.resolve([old], new, 168)
        self.assertTrue(win.early_reset)
        got = lines.day_line(win, 0, rules, new.read_at, lines.Calendar())
        self.assertAlmostEqual(got.day_target, 99 * 18 / 95)
        after_due = lines.day_line(window(), 90, rules, START + timedelta(hours=100), lines.Calendar())
        self.assertEqual((after_due.day_target, after_due.mark), (99, 99))
        reached = lines.day_line(window(), 102, rules, START + timedelta(hours=30), lines.Calendar())
        self.assertEqual((reached.day_target, reached.mark), (99, 99))

    def test_raised_lowered_override_and_midnight_rebase(self):
        for target in (40, 10):
            got = lines.day_line(window(), 20, lines.Rules(day_target=target), START + timedelta(hours=36),
                                 lines.Calendar())
            self.assertEqual(got.day_target, target)
            self.assertEqual(got.mark, 30 if target == 40 else 10)
        next_day = lines.day_line(window(), 40, lines.Rules(), START + timedelta(hours=60), lines.Calendar())
        self.assertAlmostEqual(next_day.day_target, 40 + 60 / 5)

    def test_late_start_and_quiet_weight(self):
        baseline = reading(24 + 16 / 60, 20)
        calendar = lines.Calendar(quiet_hours={"start": "22:00", "end": "06:00"})
        got = lines.day_line(window(), baseline, lines.Rules(), START + timedelta(hours=36), calendar)
        self.assertTrue(got.late_start)
        self.assertAlmostEqual(got.day_target, 20 + 80 / 6)
        self.assertAlmostEqual(got.mark, 20 + (80 / 6) * 6 / 16)
        self.assertEqual(lines.weight(START, START - timedelta(hours=1), calendar), 0)
        self.assertEqual(lines.weight(START, START + timedelta(hours=24), calendar), 16)
        all_quiet = lines.Calendar(quiet_days=frozenset({START.date()}))
        self.assertEqual(lines.weight(START, START + timedelta(hours=24), all_quiet), 0)

    def test_dst_elapsed_hours(self):
        zone = ZoneInfo("America/New_York")
        for month, day, hours in ((3, 8, 23), (11, 1, 25)):
            start = datetime(2026, month, day, tzinfo=zone).astimezone(UTC)
            end = datetime(2026, month, day + 1, tzinfo=zone).astimezone(UTC)
            self.assertEqual(lines.weight(start, end, lines.Calendar(zone)), hours)
            got = lines.day_line(window(start, 72), 0, lines.Rules(), start + timedelta(hours=12),
                                 lines.Calendar(zone))
            self.assertAlmostEqual(got.day_target, 100 * hours / 72)

    def test_target_aware_mark_is_shared(self):
        self.assertIs(lines.window_mark, meter.mark)


class ProjectionTests(unittest.TestCase):
    def test_length_drift_uses_history_and_tolerance_of_window_in_force(self):
        for start_shift in (0, 0.75):
            with self.subTest(start_shift=start_shift):
                history = [reading(104, 35),
                           meter.Reading(START + timedelta(hours=105), 40, START + timedelta(hours=start_shift),
                                         START + timedelta(hours=168 + start_shift)), reading(107, 45)]
                current = meter.Reading(START + timedelta(hours=108), 50,
                                        START + timedelta(hours=106), START + timedelta(hours=111))
                win = windows.resolve(history, current, 168)
                self.assertEqual(win.drift, "length")
                line = lines.day_line(win, history[0], lines.Rules(), current.read_at, lines.Calendar())
                got = lines.projection(history, current, win, line)
                self.assertEqual((got.status, got.baseline_hours), ("ok", 3))
                self.assertEqual(got.rate_per_hour, lines.Range(3, 11 / 3))

    def test_whole_percent_projection_uses_value_in_force_three_hours_ago(self):
        history = [reading(20, 10), reading(22, 11), reading(23, 13)]
        current = reading(24, 14)
        line = lines.day_line(window(), 0, lines.Rules(), current.read_at, lines.Calendar())
        got = lines.projection(history, current, window(), line, step=1)
        self.assertEqual(got.baseline_hours, 3)
        self.assertEqual(got.rate_per_hour, lines.Range(1, 5 / 3))
        self.assertEqual(got.projected, lines.Range(38, 55))
        self.assertEqual(got.window_projected, lines.Range(158, 255))
        self.assertEqual(got.exhausts_at, current.read_at + timedelta(hours=51))
        self.assertEqual(got.window_flag, "projected_over")

    def test_short_history_unknown_and_ranges_containing_line(self):
        current = reading(12, 10)
        line = lines.day_line(window(), 0, lines.Rules(), current.read_at, lines.Calendar())
        for history, hours in (([], 0), ([reading(11.5, 10)], 0.5)):
            got = lines.projection(history, current, window(), line)
            self.assertEqual((got.status, got.baseline_hours, got.projected), ("unknown", hours, None))
        got = lines.projection([reading(10, 10)], current, window(), line)
        self.assertEqual(got.baseline_hours, 2)
        self.assertEqual(got.rate_per_hour.low, 0)
        self.assertEqual(got.day_flag, "on_track")
        self.assertIsNone(got.exhausts_at)
        continuous = lines.projection([reading(9, 10)], current, window(), line, step=0)
        self.assertEqual(continuous.day_flag, "projected_miss")

    def test_unreadable_current_with_history_has_unknown_projection(self):
        history = [reading(9, 10)]
        win = windows.resolve([], history[0], None)
        current = meter.Reading(START + timedelta(hours=12), error="offline")
        line = lines.day_line(win, 0, lines.Rules(), current.read_at, lines.Calendar())
        got = lines.projection(history, current, win, line)
        self.assertEqual((got.status, got.baseline_hours), ("unknown", 0))

    def test_previous_windows_unreadable_and_negative_rate(self):
        current = reading(6, 5)
        line = lines.day_line(window(), 0, lines.Rules(), current.read_at, lines.Calendar())
        history = [reading(0, 90, START - timedelta(days=7)), meter.Reading(START, error="down"), reading(3, 9)]
        got = lines.projection(history, current, window(), line, step=0)
        self.assertEqual(got.rate_per_hour, lines.Range(0, 0))
        self.assertIsNone(got.exhausts_at)


class WindowLineIntegrationTests(unittest.TestCase):
    def test_jitter_keeps_day_target_steady(self):
        old = reading(10, 10)
        current = meter.Reading(START + timedelta(hours=12), 11, START + timedelta(seconds=20),
                                START + timedelta(hours=168, seconds=20))
        stable = windows.resolve([old], current, 168)
        original = lines.day_line(windows.resolve([], old, 168), 0, lines.Rules(), current.read_at, lines.Calendar())
        jittered = lines.day_line(stable, 0, lines.Rules(), current.read_at, lines.Calendar())
        self.assertEqual(original.day_target, jittered.day_target)

    def test_pending_and_drift_windows_always_give_lines(self):
        old = reading(12, 10)
        cases = [meter.Reading(START + timedelta(hours=48), 0, START + timedelta(hours=48),
                               START + timedelta(hours=216)),
                 meter.Reading(START + timedelta(hours=48), 20, START, START + timedelta(hours=200)),
                 meter.Reading(START + timedelta(hours=48), 20, START, START + timedelta(hours=169, minutes=30)),
                 meter.Reading(START + timedelta(hours=169), 20, START, START + timedelta(hours=200))]
        for current in cases:
            win = windows.resolve([old], current, 168)
            got = lines.day_line(win, 20, lines.Rules(), current.read_at, lines.Calendar())
            self.assertGreater(got.day_target, 0)
            self.assertLessEqual(got.mark, got.day_target)

    def test_fixed_due_clamped_to_reset_and_exact_late_boundary(self):
        at = START + timedelta(hours=36)
        rules = lines.Rules(target=100.5, due=START + timedelta(hours=300), cap=90)
        baseline = reading(24.25, 10)
        got = lines.day_line(window(), baseline, rules, at, lines.Calendar())
        self.assertFalse(got.late_start)
        self.assertEqual(got.aim, START + timedelta(hours=168))
        self.assertAlmostEqual(got.day_target, 10 + 90.5 / 6)

    def test_moved_drift_after_the_old_reset_still_has_a_line(self):
        old = reading(12, 10)
        current = meter.Reading(START + timedelta(hours=168, minutes=1), 20,
                                START + timedelta(minutes=30), START + timedelta(hours=169, minutes=15))
        win = windows.resolve([old], current, 168)
        self.assertEqual(win.drift, "moved")
        self.assertEqual(win.start, START + timedelta(hours=1, minutes=15))
        got = lines.day_line(win, 20, lines.Rules(), current.read_at, lines.Calendar())
        self.assertEqual(got.day_target, 100)
        self.assertAlmostEqual(got.mark, 20 + 80 / 75)


class QuietSpanTests(unittest.TestCase):
    def test_quiet_night_has_zero_mark_at_six(self):
        calendar = lines.Calendar(quiet_hours={"start": "22:00", "end": "06:00"})
        first = lines.day_line(window(), 0, lines.Rules(), START + timedelta(hours=6), calendar)
        self.assertEqual(first.mark, 0)
        rebased = lines.day_line(window(), 20, lines.Rules(), START + timedelta(hours=30), calendar)
        self.assertEqual(rebased.mark, 20)

    def test_a_quiet_day_in_a_waking_span_keeps_zero_weight(self):
        calendar = lines.Calendar(quiet_days=frozenset({START.date()}))
        got = lines.day_line(window(length=48), 0, lines.Rules(), START + timedelta(hours=12), calendar)
        self.assertEqual((got.day_target, got.mark), (0, 0))
        self.assertEqual(lines.weight(START, START + timedelta(hours=24), calendar), 0)

    def test_whole_quiet_span_uses_plain_length_for_every_weight(self):
        calendar = lines.Calendar(quiet_hours={"start": "22:00", "end": "06:00"})
        rules = lines.Rules(due=timedelta(hours=4))
        got = lines.day_line(window(), 0, rules, START + timedelta(hours=2), calendar)
        self.assertEqual((got.day_target, got.mark), (100, 50))
        calendar = lines.Calendar(quiet_days=frozenset({START.date()}))
        got = lines.day_line(window(length=24), 0, lines.Rules(), START + timedelta(hours=12), calendar)
        self.assertEqual((got.day_target, got.mark), (100, 50))
