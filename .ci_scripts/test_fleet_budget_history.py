"""Shared history integration for Fleet Budget: Writing Records and Event Log Rotation."""

from __future__ import annotations

import os
import unittest
from datetime import datetime
from unittest import mock

from fleet_budget_test_support import NOW, base_policy, fixed_timezone, lib, pool_entry

history = lib("budget_history")


def line(at, used, start="2026-12-10T00:00:00Z", reset="2026-12-17T00:00:00Z"):
    return f"{at} METER pro {at} ok used={used} start={start} resets={reset}"


class HistoryTests(unittest.TestCase):
    def setUp(self):
        fixed_timezone(self)

    def test_relative_due_and_early_reset_use_shared_window_and_line(self):
        pool = pool_entry(window_hours=168)
        data = base_policy(pool)
        rows = [{"id": "target", "kind": "target", "pool": "pro", "scope": {},
                 "value": 120, "due": "start+96h"}]
        entries = [line("2026-12-12T00:01:00Z", 25)]
        self.assertAlmostEqual(history.computed_day(rows, data, pool, NOW, entries, fleet=None), 72.5)
        entries.append(line("2026-12-12T10:00:00Z", 3, "2026-12-12T09:00:00Z", "2026-12-19T09:00:00Z"))
        self.assertAlmostEqual(history.computed_day(rows, data, pool, NOW, entries, fleet=None), 18.75)

    def test_expired_window_refuses_call_with_operator_remedy(self):
        entries = [line("2026-12-11T00:00:00Z", 25, reset="2026-12-12T00:00:00Z")]
        with self.assertRaisesRegex(lib("errors").FleetError, "--source.*window has ended"):
            history.computed_day([], base_policy(), pool_entry(), NOW, entries, fleet=None)

    def test_local_zone_accepts_colon_named_zone(self):
        with mock.patch.dict(os.environ, {"TZ": ":America/New_York"}):
            zone = history.local_zone()
        self.assertEqual(datetime(2026, 12, 12, tzinfo=zone).utcoffset().total_seconds(), -18000)

    def test_unknown_local_zone_has_contextual_error(self):
        with mock.patch.dict(os.environ, {"TZ": "Missing/Zone"}):
            with self.assertRaisesRegex(lib("errors").FleetError, "local timezone.*Missing/Zone"):
                history.local_zone()

    def test_local_zone_reads_system_zone_file_when_unset(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("TZ", None)
            self.assertIsNotNone(history.local_zone())


if __name__ == "__main__":
    unittest.main()
