#!/usr/bin/env python3
"""Tests for todos.py --at (docs/specs/task-management.md, Past Times; R-TODOS-110 to R-TODOS-112)."""

from __future__ import annotations

import contextlib
import io
import unittest
from datetime import datetime, timedelta, timezone

from todos_test_support import CliTestCase, todos
from todos_lib import yaml_lite
from todos_lib.models import parse_datetime, require_task

PAST = "2026-01-05T09:30:00Z"
LATER = "2026-01-07T00:00:00Z"


class BackdatingCase(CliTestCase):
    """Helpers over the fixture board; holds no tests of its own."""

    def task(self, task_id: str) -> dict:
        """Return a stored task."""
        return require_task(self.data(), task_id)[0]

    def ok(self, *argv: str) -> str:
        """Run a command that must succeed; return its standard output."""
        code, out, err = self.cli(*argv)
        self.assertEqual(code, 0, err)
        return out

    def refused(self, *argv: str, message: str) -> None:
        """Run a command that must exit 1 with message and leave the file as it was."""
        before = self.path.read_bytes()
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            try:
                code = todos.main([*argv, "--file", str(self.path)])
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, 1, err.getvalue())
        self.assertIn(message, err.getvalue())
        self.assertEqual(self.path.read_bytes(), before)

    def assert_recorded_now(self, record: dict) -> None:
        """Assert a record is marked historical and was written within the last minute."""
        self.assertIs(record["historical"], True)
        age = datetime.now(timezone.utc) - parse_datetime(record["recorded_at"])
        self.assertLess(abs(age), timedelta(minutes=1))


class BackdatedAddTests(BackdatingCase):
    """add --at dates a new task and marks it."""

    def test_at_dates_the_task_and_marks_it(self) -> None:
        self.ok("add", "Old work", "--at", "2026-01-05 09:30")
        task = self.task("old-work")
        self.assertEqual(task["created"], PAST)
        self.assertNotIn("completed", task)
        self.assert_recorded_now(task)
        shown = self.ok("show", "old-work")
        self.assertIn(f"  Historical: recorded {task['recorded_at']}\n", shown)

    def test_a_done_task_is_completed_at_the_same_time(self) -> None:
        self.ok("add", "Old work", "--status", "done", "--at", "2026-01-07")
        task = self.task("old-work")
        self.assertEqual((task["created"], task["completed"]), (LATER, LATER))

    def test_an_add_without_at_carries_no_mark(self) -> None:
        self.ok("add", "New work")
        self.assertFalse({"historical", "recorded_at", "status_history"} & set(self.task("new-work")))
        self.assertNotIn("istorical", self.ok("show", "new-work"))

    def test_a_repeat_matches_only_the_same_historical_task(self) -> None:
        self.assertEqual(yaml_lite.loads(self.ok("add", "Keep", "--at", PAST)), {"id": "keep-1", "created": True})
        self.assertEqual(yaml_lite.loads(self.ok("add", "Keep", "--at", PAST)), {"id": "keep-1", "created": False})
        self.assertEqual(yaml_lite.loads(self.ok("add", "Keep", "--at", LATER)), {"id": "keep-2", "created": True})

    def test_future_and_invalid_times_are_refused(self) -> None:
        self.refused("add", "Later", "--at", "2999-01-01", message="it is in the future")
        self.refused("add", "Later", "--at", "yesterday", message="argument --at: invalid timestamp")

    def test_a_hand_edit_that_drops_half_the_mark_is_refused(self) -> None:
        self.ok("add", "Old work", "--at", PAST)
        text = self.path.read_text(encoding="utf-8")
        self.path.write_text(text.replace("historical: true", ""), encoding="utf-8")
        self.refused("list", message="both historical and recorded_at")


class BackdatedStatusTests(BackdatingCase):
    """update, done, and start with --at append a marked change."""

    def setUp(self) -> None:
        super().setUp()
        self.ok("add", "Old work", "--at", PAST)

    def test_each_change_is_appended_and_done_sets_completed(self) -> None:
        self.assertIn("status=in_progress at 2026-01-06T00:00:00Z", self.ok("start", "old-work", "--at", "2026-01-06"))
        first = self.task("old-work")["status_history"][0]
        self.assertIn(f"status=done at {LATER}, completed={LATER}", self.ok("done", "old-work", "--at", LATER))
        task = self.task("old-work")
        self.assertEqual((task["status"], task["completed"]), ("done", LATER))
        self.assertEqual(task["status_history"][0], first)
        self.assertEqual([(change["status"], change["at"]) for change in task["status_history"]],
                         [("in_progress", "2026-01-06T00:00:00Z"), ("done", LATER)])
        for change in task["status_history"]:
            self.assert_recorded_now(change)
        self.assertIn(f"    - done at {LATER} (historical, recorded ", self.ok("show", "old-work"))

    def test_a_reopen_keeps_the_backdated_completion_in_the_history(self) -> None:
        self.ok("done", "old-work", "--at", LATER)
        history = self.task("old-work")["status_history"]
        self.ok("update", "old-work", "--status", "pending")
        task = self.task("old-work")
        self.assertNotIn("completed", task)
        self.assertEqual(task["status_history"], history)

    def test_a_blocked_reason_is_a_status_change(self) -> None:
        self.ok("update", "old-work", "--blocked-reason", "Vendor", "--at", LATER)
        self.assertEqual(self.task("old-work")["status_history"][0]["status"], "blocked")

    def test_a_task_with_no_time_takes_any_past_time(self) -> None:
        self.ok("done", "keep", "--at", PAST)
        self.assertEqual(self.task("keep")["completed"], PAST)

    def test_a_time_before_one_the_task_holds_is_refused(self) -> None:
        self.refused("start", "old-work", "--at", "2026-01-04", message="is before 2026-01-05T09:30:00")
        self.ok("start", "old-work", "--at", LATER)
        self.refused("done", "old-work", "--at", "2026-01-06", message="is before 2026-01-07T00:00:00")
        self.refused("update", "other", "--status", "pending", "--at", "2026-01-08",
                     message="is before 2026-11-02T00:00:00")

    def test_a_dry_run_reports_the_time_and_writes_nothing(self) -> None:
        before = self.path.read_bytes()
        self.assertIn(f"completed={LATER}", self.ok("done", "old-work", "--at", LATER, "--dry-run"))
        self.assertEqual(self.path.read_bytes(), before)

    def test_at_without_a_change_to_date_is_skipped_or_refused(self) -> None:
        self.assertEqual(self.cli("update", "old-work", "--status", "pending", "--at", LATER)[0], 0)
        self.assertNotIn("status_history", self.task("old-work"))
        self.refused("update", "old-work", "--title", "T", "--at", LATER, message="--at dates a status change")
        self.refused("update", "old-work", "--status", "done", "--created", PAST, "--at", LATER,
                     message="cannot be combined with --created")
        self.refused("done", "old-work", "--at", "2999-01-01", message="it is in the future")


if __name__ == "__main__":
    unittest.main()
