#!/usr/bin/env python3
"""Tests for todos.py add output, retried adds, and free text (docs/specs/cli-tolerance.md, todos.py section)."""

import unittest

from todos_test_support import CliTestCase
from todos_lib import yaml_lite

RETURNED = "Note: returned the existing task, which already holds this request\n"


class AddOutputTest(CliTestCase):
    def test_add_prints_the_id_and_created_as_yaml(self) -> None:
        code, out, err = self.cli("add", "Fresh task")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(yaml_lite.loads(out), {"id": "fresh-task", "created": True})

    def test_errors_go_to_stderr_as_one_line(self) -> None:
        code, out, err = self.cli("add", "Dup", "--id", "keep")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "Error: Task ID 'keep' already exists with the title 'Keep'; use another --id, "
                              "or update that task\n")


class RetriedAddTest(CliTestCase):
    def test_a_repeat_at_the_root_returns_the_open_task_and_writes_nothing(self) -> None:
        before = self.path.read_bytes()
        code, out, err = self.cli("add", "  Keep ")
        self.assertEqual((code, err), (0, RETURNED))
        self.assertEqual(yaml_lite.loads(out), {"id": "keep", "created": False})
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_repeat_under_a_parent_matches_only_that_parent(self) -> None:
        self.assertEqual(yaml_lite.loads(self.cli("add", "Child", "--parent", "parent")[1]),
                         {"id": "child", "created": False})
        self.assertEqual(yaml_lite.loads(self.cli("add", "Child")[1])["created"], True)

    def test_done_cancelled_or_an_explicit_id_never_match(self) -> None:
        self.assertEqual(yaml_lite.loads(self.cli("add", "Other")[1]), {"id": "other-1", "created": True})
        self.assertEqual(yaml_lite.loads(self.cli("add", "Done child", "--parent", "parent")[1])["created"], True)
        self.assertEqual(yaml_lite.loads(self.cli("add", "Keep", "--id", "keep-2")[1]),
                         {"id": "keep-2", "created": True})


class FreeTextTest(CliTestCase):
    def test_escaped_line_breaks_are_read_and_reported(self) -> None:
        code, _, err = self.cli("add", "Two\\nlines", "--description", "a\\nb", "--blocked-reason", "c\\nd")
        self.assertEqual(code, 0, err)
        task = self.data()["todos"][-1]
        self.assertEqual((task["title"], task["description"], task["blocked_reason"]), ("Two\nlines", "a\nb", "c\nd"))
        self.assertEqual(err, "Note: read \\n in TITLE as a line break\nNote: read \\n in --description as a line "
                              "break\nNote: read \\n in --blocked-reason as a line break\n")


if __name__ == "__main__":
    unittest.main()
