#!/usr/bin/env python3
"""Offline tests for work_log.py add-history (docs/specs/work-log.md, Historical Entries)."""

from __future__ import annotations

import unittest

from work_log_test_support import DAY, WorkLogTestCase

PAST = "2026-11-03"
RECORDED = "2026-12-17T14:30:00Z"


class AddHistoryTests(WorkLogTestCase):
    def history(self, *args: str, date: str = PAST) -> dict:
        """Add a historical done entry by coder on date, titled by the first argument or "Old work"."""
        title, *extra = args or ("Old work",)
        return self.ok("add-history", date, title, "--kind", "done", "--agent", "coder", *extra)

    def test_it_creates_the_past_days_file_with_a_marked_entry(self) -> None:
        result = self.history("Old work", "--body", "From the tracker.", "--task", "T1", "--ref", "abc")
        self.assertEqual((result["log"], result["citation"], result["created"]), (PAST, f"{PAST}:1", True))
        self.assertEqual(self.day_file(PAST, "2026-11-usnyc"), {
            "meta": {"id": PAST, "timezone": "America/New_York", "created": "2026-12-17T09:30:00-05:00",
                     "last_entry": 1},
            "entries": [{"id": 1, "kind": "done", "title": "Old work", "body": "From the tracker.", "agent": "coder",
                         "task": "T1", "refs": ["abc"], "created": "2026-11-03T00:00:00-05:00",
                         "historical": True, "recorded_at": RECORDED}]})

    def test_time_sets_created_on_that_day_in_the_roots_zone(self) -> None:
        self.history("Timed", "--time", " 14:05 ")
        entry = self.day_file(PAST, "2026-11-usnyc")["entries"][0]
        self.assertEqual((entry["created"], entry["recorded_at"]), ("2026-11-03T14:05:00-05:00", RECORDED))

    def test_without_time_created_is_midnight(self) -> None:
        self.history()
        self.assertEqual(self.day_file(PAST, "2026-11-usnyc")["entries"][0]["created"], "2026-11-03T00:00:00-05:00")

    def test_an_invalid_time_is_a_usage_error_naming_the_form(self) -> None:
        for value in ("24:00", "9:5", "2pm", "14:05:00"):
            with self.subTest(value=value):
                err = self.fails("add-history", PAST, "Old", "--kind", "done", "--agent", "coder",
                                 "--time", value, message="HH:MM")
                self.assertIn("Example: work_log.py", err)

    def test_it_appends_to_an_existing_day_and_changes_no_entry(self) -> None:
        self.add("Today's work")
        before = self.day_file()["entries"][0]
        result = self.history("Earlier today", date=DAY)
        self.assertEqual(result["citation"], f"{DAY}:2")
        entries = self.day_file()["entries"]
        self.assertEqual(entries[0], before)
        self.assertEqual((entries[1]["historical"], entries[1]["recorded_at"]), (True, RECORDED))
        self.assertNotIn("historical", entries[0])

    def test_a_repeat_adds_nothing_and_matches_only_history(self) -> None:
        self.add("Same")
        self.assertTrue(self.history("Same", date=DAY)["created"])
        again = self.history("Same", date=DAY)
        self.assertEqual((again["citation"], again["created"]), (f"{DAY}:2", False))
        self.assertEqual(self.history("Keyed", "--key", "k")["created"], True)
        self.assertEqual(self.history("Other", "--key", "k")["created"], False)

    def test_a_future_date_is_an_error_line_and_writes_nothing(self) -> None:
        err = self.fails("add-history", "2026-12-18", "Later", "--kind", "done", "--agent", "coder",
                         message="Error:")
        self.assertIn("future", err)

    def test_a_malformed_date_is_a_usage_error_naming_the_form(self) -> None:
        for date in ("2026-13-01", "11/03/2026", "yesterday", "2026-11-03@usnyc"):
            with self.subTest(date=date):
                err = self.fails("add-history", date, "Old", "--kind", "done", "--agent", "coder",
                                 message="YYYY-MM-DD")
                self.assertIn("Example: work_log.py", err)

    def test_reads_show_the_mark(self) -> None:
        self.add("Today's work")
        self.history("Old work", date=DAY)
        listed = self.ok("list")["entries"]
        self.assertNotIn("historical", listed[1])
        self.assertEqual((listed[0]["historical"], listed[0]["recorded_at"]), (True, RECORDED))
        self.assertEqual(self.ok("show", "2")["entry"]["recorded_at"], RECORDED)
        code, out, err = self.run_cli("export")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("- Historical: recorded"), 1)
        self.assertIn(f"- Historical: recorded {RECORDED}", out)

    def test_a_hand_edit_that_drops_recorded_at_is_refused(self) -> None:
        self.history()
        path = self.root / "2026-11-usnyc" / f"{PAST}.yaml"
        path.write_text(path.read_text(encoding="utf-8").replace(f"recorded_at: '{RECORDED}'", "")
                        .replace(f"recorded_at: {RECORDED}", ""), encoding="utf-8")
        self.fails("list", "--date", PAST, message="both historical and recorded_at")

    def test_type_is_a_synonym_and_help_says_backfill_only(self) -> None:
        self.ok("add-history", PAST, "Typed", "--type", "note", "--agent", "coder")
        code, out, _ = self.run_cli("add-history", "--help")
        self.assertEqual(code, 0)
        self.assertIn("never in place of add", " ".join(out.split()))


if __name__ == "__main__":
    unittest.main()
