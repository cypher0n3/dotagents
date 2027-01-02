#!/usr/bin/env python3
"""Offline tests for the work-log repairs of near-miss input (docs/specs/work-log.md)."""

from __future__ import annotations

import shutil
import unittest
from datetime import timedelta

from work_log_test_support import DAY, NOW, WorkLogTestCase, yaml_lite

YESTERDAY = "2026-12-16"
PAST = "2026-11-03"


class DaySwitchTests(WorkLogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add("Yesterday's", now=NOW - timedelta(days=1))
        self.add("Today's")

    def titles(self, *argv: str) -> tuple[list[str], str]:
        code, out, err = self.run_cli("list", *argv)
        self.assertEqual(code, 0, err)
        return [entry["title"] for entry in yaml_lite.loads(out)["entries"]], err

    def test_to_alone_reads_that_one_day_with_a_note(self) -> None:
        titles, err = self.titles("--to", YESTERDAY)
        self.assertEqual(titles, ["Yesterday's"])
        self.assertIn(f"Note: defaulted --from to {YESTERDAY}", err)

    def test_date_with_from_ends_the_range_at_the_date(self) -> None:
        titles, err = self.titles("--date", DAY, "--from", YESTERDAY)
        self.assertEqual(titles, ["Yesterday's", "Today's"])
        self.assertIn("Note:", err)

    def test_date_with_to_starts_the_range_at_the_date(self) -> None:
        titles, err = self.titles("--date", YESTERDAY, "--to", DAY)
        self.assertEqual(titles, ["Yesterday's", "Today's"])
        self.assertIn("Note:", err)

    def test_date_beside_a_whole_range_is_dropped_with_a_note(self) -> None:
        titles, err = self.titles("--date", "2026-01-01", "--from", YESTERDAY, "--to", YESTERDAY)
        self.assertEqual(titles, ["Yesterday's"])
        self.assertIn("Note: ignored --date", err)

    def test_a_reversed_range_is_swapped_with_a_note(self) -> None:
        titles, err = self.titles("--from", DAY, "--to", YESTERDAY)
        self.assertEqual(titles, ["Yesterday's", "Today's"])
        self.assertIn(f"Note: swapped --from and --to: read {YESTERDAY} to {DAY}", err)


class ExportDaySwitchTests(WorkLogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add("Yesterday's", now=NOW - timedelta(days=1))
        self.add("Today's")

    def test_export_to_alone_reads_that_one_day_with_a_note(self) -> None:
        code, out, err = self.run_cli("export", "--to", YESTERDAY)
        self.assertEqual(code, 0, err)
        self.assertIn("Yesterday's", out)
        self.assertNotIn("Today's", out)
        self.assertIn(f"Note: defaulted --from to {YESTERDAY}", err)

    def test_export_reversed_range_is_swapped_with_a_note(self) -> None:
        code, out, err = self.run_cli("export", "--from", DAY, "--to", YESTERDAY)
        self.assertEqual(code, 0, err)
        self.assertIn("Yesterday's", out)
        self.assertIn("Today's", out)
        self.assertIn("Note: swapped --from and --to", err)


class HistoryInputTests(WorkLogTestCase):
    def history(self, date: str, *extra: str) -> tuple[int, str]:
        code, _, err = self.run_cli("add-history", date, "Old", "--kind", "done", "--agent", "coder", *extra)
        return code, err

    def created(self, date: str = PAST) -> str:
        return self.day_file(date, "2026-11-usnyc")["entries"][0]["created"]

    def test_yesterday_and_today_name_a_day(self) -> None:
        for word, day, folder in (("yesterday", YESTERDAY, "2026-12-usnyc"), ("Today", DAY, "2026-12-usnyc")):
            with self.subTest(word=word):
                code, err = self.history(word)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.day_file(day, folder)["entries"][0]["historical"], True)

    def test_a_zone_code_on_the_date_is_ignored_with_a_note(self) -> None:
        code, err = self.history(f"{PAST}@usnyc")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: ignored @usnyc", err)
        self.assertEqual(self.created(), "2026-11-03T00:00:00-05:00")

    def test_no_note_is_printed_when_the_command_fails(self) -> None:
        code, _, err = self.run_cli("add-history", "2026-12-18@usnyc", "Old", "--kind", "done", "--agent", "coder",
                                    "--time", "905")
        self.assertEqual(code, 1)
        self.assertNotIn("Note:", err)

    def test_a_future_day_is_still_refused_with_a_remedy(self) -> None:
        self.fails("add-history", "2026-12-18", "Old", "--kind", "done", "--agent", "coder",
                   message="use add for something happening now")

    def test_short_and_packed_times_are_repaired_with_a_note(self) -> None:
        for given, fixed, created in (
                ("9:05", "09:05", "09:05"), ("1405", "14:05", "14:05"), ("905", "09:05", "09:05")):
            with self.subTest(given=given):
                self.base_reset()
                code, err = self.history(PAST, "--time", given)
                self.assertEqual(code, 0, err)
                self.assertIn(f"Note: read --time {given} as {fixed}", err)
                self.assertEqual(self.created(), f"2026-11-03T{created}:00-05:00")

    def base_reset(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


class AppendTests(WorkLogTestCase):
    def test_no_agent_takes_the_entrys_agent_with_a_note(self) -> None:
        self.add()
        code, _, err = self.run_cli("append", "1", "--text", "Merged.", now=NOW + timedelta(minutes=1))
        self.assertEqual(code, 0, err)
        self.assertIn("Note: defaulted --agent to coder", err)
        self.assertEqual(self.day_file()["entries"][0]["appends"][0]["by"], "coder")

    def test_no_agent_on_an_entry_without_one_leaves_by_out(self) -> None:
        self.ok("add", "Built it", "--kind", "done")
        code, _, err = self.run_cli("append", "1", "--text", "Merged.", now=NOW + timedelta(minutes=1))
        self.assertEqual(code, 0, err)
        self.assertIn("Note:", err)
        self.assertNotIn("by", self.day_file()["entries"][0]["appends"][0])
        code, out, err = self.run_cli("export")
        self.assertEqual(code, 0, err)
        self.assertIn("Merged.", out)

    def test_a_clock_slightly_behind_is_clamped_with_a_note(self) -> None:
        self.add()
        code, _, err = self.run_cli("append", "1", "--text", "x", "--agent", "a", now=NOW - timedelta(minutes=1))
        self.assertEqual(code, 0, err)
        self.assertIn("Note: the clock is behind the entry's last time", err)
        self.assertEqual(self.day_file()["entries"][0]["appends"][0]["at"], "2026-12-17T09:30:00-05:00")

    def test_a_clock_exactly_24_hours_behind_is_clamped(self) -> None:
        self.add()
        code, _, err = self.run_cli("append", f"{DAY}:1", "--text", "x", "--agent", "a", now=NOW - timedelta(hours=24))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.day_file()["entries"][0]["appends"][0]["at"], "2026-12-17T09:30:00-05:00")

    def test_a_clock_far_behind_is_refused_with_a_remedy(self) -> None:
        self.add()
        self.fails("append", f"{DAY}:1", "--text", "x", "--agent", "a", now=NOW - timedelta(hours=25),
                   message="set the clock")


if __name__ == "__main__":
    unittest.main()
